"""Heating application entry point and DI container for Intelligent Heating Pilot."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.util import dt as dt_util

from .application.actuators import DirectPreheatActuator, RoutingPreheatActuator
from .application.heating_cycle_lifecycle_manager import HeatingCycleLifecycleManager
from .application.heating_cycle_lifecycle_manager_factory import (
    HeatingCycleLifecycleManagerFactory,
)
from .application.lhs_lifecycle_manager import LhsLifecycleManager
from .application.lhs_lifecycle_manager_factory import LhsLifecycleManagerFactory
from .application.orchestrator import HeatingOrchestrator
from .application.slot_sources import CombinedTimeslotReader
from .application.use_cases import (
    CalculateAnticipationUseCase,
    ChooseLearningModeUseCase,
    CompareCycleDetectionUseCase,
    ControlPreheatingUseCase,
    LearnCoolingUseCase,
    LearningInsightsUseCase,
    ManageCycleExclusionsUseCase,
    ScheduleAnticipationActionUseCase,
    TrackPreheatArrivalUseCase,
    UpdateCacheDataUseCase,
)
from .const import (
    CONF_IHP_ENABLED,
    DECISION_MODE_SIMPLE,
    DOMAIN,
    EVENT_COOLING_UPDATED,
    EVENT_DEAD_TIME_UPDATED,
)
from .domain.constants import DEFAULT_LEARNED_SLOPE
from .domain.interfaces.device_config_reader_interface import DeviceConfig
from .domain.interfaces.scheduler_reader_interface import ISchedulerReader
from .domain.services import (
    ContextualLHSCalculatorService,
    DeadTimeCalculationService,
    GlobalLHSCalculatorService,
    HeatingCycleService,
    PredictionService,
)
from .domain.services.contextual_hour import contextual_hour
from .domain.services.preheat_session_policy import PreheatSessionPolicy
from .domain.services.rise_cycle_extraction_service import RiseCycleExtractionService
from .domain.services.rise_identification_service import RiseIdentificationService
from .domain.services.switchable_cycle_detector import SwitchableCycleDetector
from .domain.value_objects import SchedulerKind
from .domain.value_objects.cooling import CoolingReport
from .domain.value_objects.cycle_detection_mode import (
    DEFAULT_LEARNING_DETECTION_MODE,
    CycleDetectionMode,
)
from .domain.value_objects.relearn_scope import RelearnScope
from .infrastructure.adapters import (
    HAClimateCommander,
    HAClimateDataReader,
    HAContextReader,
    HACoolingSegmentStorage,
    HacsRunActionActuator,
    HAEnvironmentReader,
    HAHeatingCycleStorage,
    HALhsStorage,
    HAPreheatArrivalStorage,
    HAPreheatRecordStorage,
    HASchedulerOwnershipResolver,
    HASchedulerReader,
    HASunReader,
    HATimerScheduler,
    find_window_sensor,
)
from .infrastructure.adapters.climate_scheduler_reader import HAClimateSchedulerReader
from .infrastructure.adapters.cycle_exclusion_storage import HACycleExclusionStorage
from .infrastructure.adapters.learning_mode_storage import HALearningModeStorage
from .infrastructure.adapters.native_schedule_reader import (
    HANativeScheduleReader,
    NativeScheduleSettings,
)
from .infrastructure.adapters.preset_temperature_resolver import HAPresetTemperatureResolver
from .infrastructure.adapters.schedule_slot_lookup import HAScheduleSlotLookup
from .infrastructure.adapters.wake_up_source_reader import HAWakeUpSourceReader
from .infrastructure.event_bridge import HAEventBridge

_LOGGER = logging.getLogger(__name__)


class HeatingApplication:
    """Heating application entry point and DI container.

    This class:
    - Creates and wires adapters
    - Creates application service
    - Setups event bridge
    - Exposes data for sensors (via application service)

    NO business logic - pure dependency injection and lifecycle management.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        device_config: DeviceConfig,
    ) -> None:
        """Initialize the coordinator with dependency injection.

        Args:
            hass: Home Assistant instance
            device_config: Complete device configuration (injected, not read from config_entry)

        NOTE: config_entry is NOT passed here. This respects DDD principles:
        - The domain/application layer does NOT depend on HA infrastructure (ConfigEntry)
        - All configuration comes from the value object (DeviceConfig)
        - For entry_id-based operations, use device_config.device_id
        """
        _LOGGER.debug("Initializing HeatingApplication with injected DeviceConfig")

        self.hass = hass
        self._device_id = device_config.device_id  # Store entry ID for adapter creation

        # Store immutable device configuration
        self._device_config = device_config

        # Extract configuration from DeviceConfig (NOT from config_entry!)
        # This is the key change: we read from the injected value object
        self._climate_id = device_config.climate_entity_id
        self._scheduler_ids = device_config.scheduler_entities
        self._wake_up_sources = device_config.wake_up_sources
        self._wake_up_source_ids = [source.entity_id for source in self._wake_up_sources]
        self._humidity_in_id = device_config.humidity_in_entity_id
        self._humidity_out_id = device_config.humidity_out_entity_id
        self._temperature_out_id = device_config.temperature_out_entity_id
        self._cloud_cover_id = device_config.cloud_cover_entity_id
        self._data_retention_days = device_config.lhs_retention_days
        self._decision_mode = DECISION_MODE_SIMPLE

        # Heating cycle detection parameters
        self._temp_delta_threshold = device_config.temp_delta_threshold
        self._cycle_split_duration_minutes = device_config.cycle_split_duration_minutes
        self._min_cycle_duration_minutes = device_config.min_cycle_duration_minutes
        self._max_cycle_duration_minutes = device_config.max_cycle_duration_minutes
        self._dead_time_minutes = device_config.dead_time_minutes
        self._auto_learning = device_config.auto_learning
        self._safety_shutoff_grace_minutes = device_config.safety_shutoff_grace_minutes

        # IHP enabled state
        self._ihp_enabled = device_config.ihp_enabled
        # Serializes async_update and async_relearn: an update that
        # read the learned data before a reset must not put the old LHS back
        # into the sensor caches after it.
        self._learning_lock = asyncio.Lock()

        # Infrastructure adapters
        self._lhs_storage: HALhsStorage | None = None
        self._cycle_storage: HAHeatingCycleStorage | None = None
        self._scheduler_reader: ISchedulerReader | None = None
        self._preheat_actuator: RoutingPreheatActuator | None = None
        self._environment_reader: HAEnvironmentReader | None = None
        self._context_reader: HAContextReader | None = None
        self._climate_data_reader: HAClimateDataReader | None = None
        self._timer_scheduler: HATimerScheduler | None = None

        # Orchestrator (coordinates use cases)
        self._orchestrator: Any | None = None

        # What the Lovelace card reads and changes (#329)
        self._learning_insights: LearningInsightsUseCase | None = None
        self._cycle_detection: CompareCycleDetectionUseCase | None = None
        # The detection mode learning uses, and the user's choice of it (#351)
        self._cycle_detector: SwitchableCycleDetector | None = None
        self._learning_mode_choice: ChooseLearningModeUseCase | None = None
        self._cycle_exclusions: ManageCycleExclusionsUseCase | None = None

        # How the room cools once its heater stopped (#332)
        self._cooling: LearnCoolingUseCase | None = None

        # Lifecycle managers
        self._heating_cycle_manager: HeatingCycleLifecycleManager | None = None
        self._lhs_manager: LhsLifecycleManager | None = None

        # Event bridge
        self._event_bridge: HAEventBridge | None = None

        # Cached data for sensors (refreshed by application service)
        self._last_anticipation_data: dict[str, Any] | None = None
        self._lhs_cache: float = 2.0  # Default global LHS
        self._contextual_lhs_cache: dict[int, float] = {}  # Contextual LHS by hour (0-23)

        # Config entry for options updates (set later via setup_config_entry_access)
        self._config_entry: ConfigEntry | None = None
        # What the device was loaded with (data and options, minus the live toggle): the options
        # menu compares it with the stored entry to know what "Apply" would change (#302).
        self._options_snapshot: dict[str, Any] | None = None
        # The IHP enabled flag the update listener last handled.
        self.ihp_enabled_applied: bool = device_config.ihp_enabled

    def _native_schedule_settings(self) -> NativeScheduleSettings:
        """Build how native schedule blocks are read and used, from the device configuration."""
        config = self._device_config
        return NativeScheduleSettings(
            drive_enabled=config.native_schedule_drive,
            preset_key=config.native_schedule_preset_key,
            temperature_key=config.native_schedule_temperature_key,
            fallback_preset=config.native_schedule_fallback_preset,
        )

    def _build_preheat_actuator(
        self, ownership_resolver: HASchedulerOwnershipResolver
    ) -> RoutingPreheatActuator:
        """Build the actuator that serves each scheduler kind.

        This is where the choice of mode lives: HACS Scheduler delegates to its own run-action
        command; Climate Scheduler and ha-chauffage are driven directly; a native schedule is driven directly only
        when the user opted in. Any other kind has no actuator and is computed only.

        Args:
            ownership_resolver: Tells which integration owns a scheduler entity.

        Returns:
            The routing actuator the use cases call.
        """
        direct = self._build_direct_actuator()
        routes: dict[SchedulerKind, Any] = {
            SchedulerKind.HACS: HacsRunActionActuator(self.hass),
            SchedulerKind.CLIMATE_SCHEDULER: direct,
            SchedulerKind.CHAUFFAGE: direct,
        }
        if self._device_config.native_schedule_drive:
            routes[SchedulerKind.NATIVE] = direct
        if self._wake_up_sources:
            routes[SchedulerKind.TIMESTAMP] = direct
        return RoutingPreheatActuator(ownership_resolver, routes)

    def _build_timeslot_reader(
        self, ownership_resolver: HASchedulerOwnershipResolver
    ) -> ISchedulerReader:
        """Build the reader that gives the next deadline: schedulers and wake-up sources as one.

        Without a wake-up source the schedulers' reader is returned as it is, so an IHP that
        does not use the feature runs exactly the code it ran before.

        Args:
            ownership_resolver: Tells which integration owns a scheduler entity.

        Returns:
            The reader every consumer of the next slot uses.
        """
        presets = HAPresetTemperatureResolver(
            self.hass, self._climate_id, self._device_config.preset_temperatures
        )
        schedulers = HASchedulerReader(
            self.hass,
            self._scheduler_ids,
            climate_entity_id=self._climate_id,
            native_settings=self._native_schedule_settings(),
            ownership_resolver=ownership_resolver,
            preset_resolver=presets,
        )
        if not self._wake_up_sources:
            return schedulers
        return CombinedTimeslotReader(
            scheduler_reader=schedulers,
            source_reader=HAWakeUpSourceReader(self.hass),
            sources=self._wake_up_sources,
            preset_resolver=presets,
            now=dt_util.now,
            slot_lookup=self._build_slot_lookup(ownership_resolver, presets),
            climate_reader=self._climate_data_reader,
            record_store=self._record_store,
        )

    def _build_slot_lookup(
        self, ownership_resolver: HASchedulerOwnershipResolver, presets: HAPresetTemperatureResolver
    ) -> HAScheduleSlotLookup | None:
        """Build the lookup that tells the schedule slots around a wake-up time.

        Only built when a source takes its target from the schedule and there is a scheduler:
        otherwise no source would ever ask for it.
        """
        if not self._scheduler_ids or not any(
            source.target_from_schedule for source in self._wake_up_sources
        ):
            return None
        return HAScheduleSlotLookup(
            self.hass,
            self._scheduler_ids,
            ownership_resolver,
            HANativeScheduleReader(self.hass, self._native_schedule_settings()),
            HAClimateSchedulerReader(self._climate_id),
            presets,
        )

    def _build_direct_actuator(self) -> DirectPreheatActuator:
        """Build the actuator that applies a slot's action to the climate entity itself."""
        climate_reader = self._climate_data_reader
        if climate_reader is None:
            raise RuntimeError("The climate data reader must exist before the actuator is built")
        return DirectPreheatActuator(
            commander=HAClimateCommander(self.hass, self._climate_id),
            climate_reader=climate_reader,
            record_store=self._record_store,
            policy=PreheatSessionPolicy(),
            now=dt_util.now,
            configured_entities=lambda: frozenset(
                [*self._scheduler_ids, *self._wake_up_source_ids]
            ),
        )

    async def async_load(self) -> None:
        """Load and initialize all components."""
        # Create infrastructure adapters
        self._lhs_storage = HALhsStorage(
            self.hass, self._device_id, retention_days=self._data_retention_days
        )

        # Create cycle cache for incremental cycle extraction
        self._cycle_storage = HAHeatingCycleStorage(
            self.hass, self._device_id, retention_days=self._data_retention_days
        )
        # Cycles the user excluded from learning, kept apart from the cycles (#329)
        exclusion_storage = HACycleExclusionStorage(self.hass, self._device_id)

        # Import recorder queue for HAClimateDataReader
        from .infrastructure.recorder_queue import get_recorder_queue

        self._climate_data_reader = HAClimateDataReader(
            self.hass, get_recorder_queue(self.hass), self._climate_id
        )

        self._record_store = HAPreheatRecordStorage(self.hass, self._device_id)
        # Arrivals of driven preheats, from which the prediction confidence comes (#301)
        self._arrival_tracker = TrackPreheatArrivalUseCase(
            store=HAPreheatArrivalStorage(self.hass, self._device_id),
            climate_reader=self._climate_data_reader,
            now=dt_util.now,
            retention_days=self._data_retention_days,
            learning_mode=lambda: self.learning_mode,
        )
        ownership_resolver = HASchedulerOwnershipResolver(
            self.hass, wake_up_source_ids=frozenset(self._wake_up_source_ids)
        )
        self._scheduler_reader = self._build_timeslot_reader(ownership_resolver)

        self._preheat_actuator = self._build_preheat_actuator(ownership_resolver)
        self._environment_reader = HAEnvironmentReader(
            self.hass,
            self._climate_id,
            outdoor_temp_entity_id=self._temperature_out_id,
            humidity_in_entity_id=self._humidity_in_id,
            humidity_out_entity_id=self._humidity_out_id,
            cloud_cover_entity_id=self._cloud_cover_id,
        )
        self._context_reader = HAContextReader(
            self.hass,
            outdoor_temp_entity_id=self._temperature_out_id,
            humidity_in_entity_id=self._humidity_in_id,
            humidity_out_entity_id=self._humidity_out_id,
            cloud_cover_entity_id=self._cloud_cover_id,
        )

        # Create timer scheduler adapter
        self._timer_scheduler = HATimerScheduler(self.hass)

        # Create domain services (they're stateless, can be created once)
        # Pluggable cycle detection modes (#351): IHP learns from one, the card compares them
        detectors = {
            CycleDetectionMode.THRESHOLDS: HeatingCycleService(
                temp_delta_threshold=self._temp_delta_threshold,
                cycle_split_duration_minutes=self._cycle_split_duration_minutes,
                min_cycle_duration_minutes=self._min_cycle_duration_minutes,
                max_cycle_duration_minutes=self._max_cycle_duration_minutes,
                safety_shutoff_grace_minutes=self._safety_shutoff_grace_minutes,
            ),
            CycleDetectionMode.RISE_FIT: RiseCycleExtractionService(
                RiseIdentificationService(temp_delta_threshold=self._temp_delta_threshold)
            ),
        }
        # Learning extracts its cycles with the mode the user chose; the default until then
        self._cycle_detector = SwitchableCycleDetector(detectors, DEFAULT_LEARNING_DETECTION_MODE)
        self._learning_mode_choice = ChooseLearningModeUseCase(
            device_id=self._device_id,
            detector=self._cycle_detector,
            store=HALearningModeStorage(self.hass, self._device_id),
            relearn=lambda: self.async_relearn(RelearnScope.CYCLES),
        )
        await self._learning_mode_choice.restore()
        heating_cycle_service = self._cycle_detector
        global_lhs_calculator = GlobalLHSCalculatorService()
        contextual_lhs_calculator = ContextualLHSCalculatorService(
            local_tz=dt_util.get_default_time_zone()
        )

        # Create LHS lifecycle manager FIRST (required by heating_cycle_manager)
        self._lhs_manager = LhsLifecycleManagerFactory.create(
            model_storage=self._lhs_storage,
            global_lhs_calculator=global_lhs_calculator,
            contextual_lhs_calculator=contextual_lhs_calculator,
            timer_scheduler=self._timer_scheduler,
        )

        # Learns from the history read for the heating cycles (#332)
        self._cooling = LearnCoolingUseCase(
            device_id=self._device_id,
            store=HACoolingSegmentStorage(self.hass, self._device_id),
            sun_reader=HASunReader(self.hass),
            now=dt_util.now,
            retention_days=lambda: self._data_retention_days,
            on_learned=self._fire_cooling_updated_event,
        )
        await self._cooling.restore()

        # Create heating cycle lifecycle manager (after LHS manager is available)
        self._heating_cycle_manager = HeatingCycleLifecycleManagerFactory.create(
            hass=self.hass,
            device_config=self._device_config,
            heating_cycle_service=heating_cycle_service,
            cycle_cache=self._cycle_storage,
            timer_scheduler=self._timer_scheduler,
            model_storage=self._lhs_storage,
            lhs_lifecycle_manager=self._lhs_manager,
            dead_time_updated_callback=self._fire_dead_time_updated_event,
            on_extraction_complete_callback=self._on_extraction_complete,
            cycle_exclusion_storage=exclusion_storage,
            on_history_read=self._cooling.learn_from_history,
        )
        self._learning_insights = LearningInsightsUseCase(
            device_id=self._device_id,
            heating_cycle_manager=self._heating_cycle_manager,
            lhs_manager=self._lhs_manager,
            contextual_lhs_calculator=contextual_lhs_calculator,
            exclusion_storage=exclusion_storage,
            record_store=self._record_store,
            arrival_tracker=self._arrival_tracker,
        )
        self._cycle_detection = CompareCycleDetectionUseCase(
            device_id=self._device_id,
            read_history=self._heating_cycle_manager.read_history,
            detectors=detectors,
            learning_mode=lambda: self.learning_mode,
            contextual_lhs_calculator=contextual_lhs_calculator,
            exclusion_storage=exclusion_storage,
            stored_cycles=self._heating_cycle_manager.get_stored_cycles,
        )
        self._cycle_exclusions = ManageCycleExclusionsUseCase(
            device_id=self._device_id,
            exclusion_storage=exclusion_storage,
            heating_cycle_manager=self._heating_cycle_manager,
            on_learning_changed=self._refresh_caches_and_publish,
        )

        # Create use cases for orchestrator
        _LOGGER.debug("Creating use cases for orchestrator")

        # Create services directly (they're simple domain services, not state-dependent)
        prediction_service = PredictionService()
        dead_time_calculator = DeadTimeCalculationService()

        calculate_anticipation = CalculateAnticipationUseCase(
            scheduler_reader=self._scheduler_reader,
            environment_reader=self._environment_reader,
            climate_data_reader=self._climate_data_reader,
            heating_cycle_manager=self._heating_cycle_manager,
            lhs_lifecycle_manager=self._lhs_manager,
            prediction_service=prediction_service,
            dead_time_calculator=dead_time_calculator,
            auto_learning=self._auto_learning,
            default_dead_time_minutes=self._dead_time_minutes,
            lhs_storage=self._lhs_storage,
            sun_reader=HASunReader(self.hass),
        )

        control_preheating = ControlPreheatingUseCase(
            preheat_actuator=self._preheat_actuator,
            climate_data_reader=self._climate_data_reader,
        )

        schedule_anticipation_action = ScheduleAnticipationActionUseCase(
            scheduler_reader=self._scheduler_reader,
            timer_scheduler=self._timer_scheduler,
            control_preheating_use_case=control_preheating,  # Delegate state management
            anticipation_recalc_tolerance_minutes=self._device_config.anticipation_recalc_tolerance_minutes,
        )

        update_cache = UpdateCacheDataUseCase(
            cycle_storage=self._cycle_storage,
            lhs_storage=self._lhs_storage,
            lhs_lifecycle_manager=self._lhs_manager,
            heating_cycle_manager=self._heating_cycle_manager,
        )

        # Create orchestrator
        self._orchestrator = HeatingOrchestrator(
            calculate_anticipation=calculate_anticipation,
            control_preheating=control_preheating,
            schedule_anticipation_action=schedule_anticipation_action,
            update_cache=update_cache,
            track_arrival=self._arrival_tracker,
        )
        # Wire the timer-fired blocked-scheduler retry path (breaks the
        # construction-order circular dependency: the orchestrator needs
        # schedule_anticipation_action to exist first). Routed through
        # _learning_lock so this re-entry cannot interleave with the periodic
        # recalculation in _async_update_locked(), which mutates the same
        # use-case state.
        schedule_anticipation_action.set_on_scheduler_blocked(
            self._retry_anticipation_after_blocked_scheduler_locked
        )
        schedule_anticipation_action.set_on_deadline(self.async_update)
        _LOGGER.debug("Orchestrator created successfully")

        # Create event bridge
        self._event_bridge = HAEventBridge(
            self.hass,
            self._orchestrator,
            self._climate_id,
            [*self._scheduler_ids, *self._wake_up_source_ids],
            self._recalculation_trigger_entity_ids(),
            entry_id=self._device_id,
            get_ihp_enabled_func=self.is_ihp_enabled,
        )

        # Load initial data
        if self._lhs_manager:
            self._lhs_cache = await self._lhs_manager.get_global_lhs()
            # Also load contextual LHS cache for all hours
            await self._load_contextual_lhs_cache()

        # NOTE: Cycle extraction is deferred to async_initialize_cycle_extraction()
        # which is called after HA fully started (EVENT_HOMEASSISTANT_STARTED)
        # to ensure VTherm entity is available before querying its history.
        # See __init__.py async_setup_entry for the deferred initialization logic.

        _LOGGER.info(
            "[%s] Coordinator initialized (VTherm: %s, Schedulers: %d)",
            self._device_id,
            self._climate_id,
            len(self._scheduler_ids),
        )

        # NOTE: Initial update is now deferred to async_setup_entry to avoid blocking
        # the config flow during device creation (prevents HA watchdog restart).
        # See async_setup_entry for the deferred update logic.

    def _recalculation_trigger_entity_ids(self) -> list[str]:
        """Return the optional sources whose changes warrant a recalculation.

        Only the values the prediction reads live (humidity, cloud coverage)
        belong here. The outdoor temperature is left out: the prediction does
        not use it, and each change would rerun the anticipation for nothing
        (#227). Cycle extraction reads its history on its own.
        """
        sources = (self._humidity_in_id, self._humidity_out_id, self._cloud_cover_id)
        return [entity_id for entity_id in sources if entity_id]

    async def _load_contextual_lhs_cache(self) -> None:
        """Load contextual LHS values for all hours from storage.

        This populates the synchronous cache with contextual LHS values
        that were previously calculated and stored.
        """
        if not self._lhs_manager:
            return

        try:
            # Rebuilt from scratch so hours no longer learned drop out of the cache
            contextual_cache: dict[int, float] = {}
            for hour in range(24):
                # Only learned values: a global fallback must not show up as contextual
                contextual_lhs = await self._lhs_manager.get_learned_contextual_lhs(hour)
                if contextual_lhs is not None:
                    contextual_cache[hour] = contextual_lhs
                    _LOGGER.debug(
                        "Loaded contextual LHS from storage: hour %d = %.2f °C/h",
                        hour,
                        contextual_lhs,
                    )
            self._contextual_lhs_cache = contextual_cache
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Failed to load contextual LHS cache: %s", exc, exc_info=True)

    def setup_config_entry_access(self, config_entry: ConfigEntry) -> None:
        """Set config_entry reference for options updates.

        This is called after async_load to enable set_ihp_enabled to persist
        state changes back to the config entry.

        Args:
            config_entry: The config entry for this device
        """
        self._config_entry = config_entry

    def setup_listeners(self) -> None:
        """Setup event listeners via event bridge."""
        if self._event_bridge:
            self._event_bridge.setup_listeners()

    async def async_initialize_cycle_extraction(self, whole_history: bool = False) -> None:
        """Initialize cycle extraction and schedule 24h periodic refresh.

        This method MUST be called after EVENT_HOMEASSISTANT_STARTED to ensure
        the VTherm entity is available before querying its history.

        This method:
        - Verifies VTherm entity is available
        - Performs initial extraction over retention window
        - Schedules 24h periodic refresh timer
        - Logs initialization with retention days

        Args:
            whole_history: Read every missing day at once rather than the most recent ones.
        """
        _LOGGER.debug("Entering async_initialize_cycle_extraction for device=%s", self._device_id)

        try:
            # Check if cycle extraction is enabled
            if self._data_retention_days <= 0:
                _LOGGER.debug(
                    "Cycle extraction disabled (history_lookback_days=%d)",
                    self._data_retention_days,
                )
                return

            # Sanity checks
            if not self._device_config:
                _LOGGER.warning("Cannot initialize cycle refresh: device_config not available")
                return

            if not self._heating_cycle_manager:
                _LOGGER.warning("Cannot initialize cycle refresh: manager not available")
                return

            # Verify VTherm entity exists before attempting to query its history
            vtherm_state = self.hass.states.get(self._climate_id)
            if vtherm_state is None:
                _LOGGER.error(
                    "Cannot initialize cycle extraction: VTherm entity %s not found. "
                    "Ensure the climate entity is loaded before IHP starts.",
                    self._climate_id,
                )
                return

            _LOGGER.debug(
                "Initializing cycle extraction: device_id=%s, retention=%d days",
                self._device_config.device_id,
                self._data_retention_days,
            )

            # Trigger cache refresh: schedules 24h timer and extracts missing days asynchronously
            await self._heating_cycle_manager.refresh_heating_cycle_cache(
                whole_history=whole_history
            )

            _LOGGER.info(
                "Cycle extraction initialized: device=%s, retention=%d days (async)",
                self._device_config.device_id,
                self._data_retention_days,
            )

            _LOGGER.debug(
                "Exiting async_initialize_cycle_extraction for device=%s", self._device_id
            )

        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error(
                "Failed to initialize cycle extraction for %s: %s",
                self._climate_id,
                err,
                exc_info=True,
            )

    async def _update_global_lhs_from_cycles(self, cycles: list) -> None:
        """Update global LHS in model storage from extracted cycles.

        This method calculates the global learned heating slope (LHS) from
        all extracted cycles and persists it to model storage for later use
        as a fallback when no contextual data is available.

        Args:
            cycles: List of HeatingCycle objects
        """
        if not cycles or not self._lhs_manager:
            return

        try:
            global_lhs = await self._lhs_manager.update_global_lhs_from_cycles(cycles)

            # Refresh cache so sensors reflect updated value
            await self.refresh_caches()

            _LOGGER.info(
                "Updated global LHS from %d cycles: %.2f°C/h",
                len(cycles),
                global_lhs,
            )

        except Exception as exc:  # pylint: disable=broad-except
            _LOGGER.warning(
                "Failed to update global LHS from cycles: %s",
                exc,
                exc_info=True,
            )

    async def async_notify_retention_change(self, new_retention_days: int) -> None:
        """Handle configuration change for retention/history lookback.

        Called from config flow when history_lookback_days changes.

        Args:
            new_retention_days: New retention window in days
        """
        _LOGGER.debug(
            "Retention change notification: old=%d, new=%d",
            self._data_retention_days,
            new_retention_days,
        )

        try:
            # Update stored retention days
            self._data_retention_days = new_retention_days

            # Delegate to use case for reconfiguration handling
            if self._heating_cycle_manager:
                await self._heating_cycle_manager.on_retention_change(new_retention_days)
            else:
                _LOGGER.debug("No active cycle manager; cannot propagate retention change")

            # Note: LhsLifecycleManager receives cycles from HeatingCycleLifecycleManager
            # No need to call on_retention_change directly since cascade handles it

        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.warning("Error handling retention change: %s", err, exc_info=True)

    def request_startup_publish(self) -> None:
        """Run the first calculation after startup and publish it to the sensors.

        Recalculations requested while Home Assistant was starting were dropped, so
        this one is forced: an anticipation unchanged since then would otherwise be
        discarded as a duplicate and the sensors would not refresh.
        """
        _LOGGER.debug("Requesting startup publish for device=%s", self._device_id)
        self.hass.async_create_task(self._refresh_caches_and_publish())

    async def async_update(self) -> None:
        """Trigger anticipation calculation and cache results for sensors."""
        async with self._learning_lock:
            await self._async_update_locked()

    async def _retry_anticipation_after_blocked_scheduler_locked(
        self, blocked_entity_id: str
    ) -> None:
        """Re-enter the anticipation cycle after a timer-fired block, under the lock.

        Wired as ScheduleAnticipationActionUseCase's ``on_scheduler_blocked``
        callback. Holds ``_learning_lock`` so this re-entry cannot interleave
        with ``_async_update_locked()``'s periodic recalculation, which
        mutates the same use-case state (#64).

        Args:
            blocked_entity_id: Scheduler entity id confirmed blocked.
        """
        if not self._orchestrator:
            return
        async with self._learning_lock:
            await self._orchestrator.retry_anticipation_after_blocked_scheduler(blocked_entity_id)

    async def _async_update_locked(self) -> None:
        """Run async_update while holding the learning lock."""
        if not self._orchestrator:
            return

        # Options can change while HA starts: the startup publish recalculates once it has
        # started, so an update before then would only read entities not yet available.
        if self.hass.state is not CoreState.running:
            _LOGGER.debug("Home Assistant still starting, deferring update")
            return

        # Calculate and schedule via orchestrator (passing IHP enabled state)
        anticipation_data = await self._orchestrator.calculate_and_schedule_anticipation(
            ihp_enabled=self._ihp_enabled
        )

        # Cache for sensors
        self._last_anticipation_data = anticipation_data

        # The anticipation's dead time is not stored as learned: until cycles are
        # learned it is the configured one (#224). Only the cycle extraction stores it.

        # Refresh LHS caches
        if self._lhs_manager:
            self._lhs_cache = await self._lhs_manager.get_global_lhs()

            # Reload contextual LHS cache for the scheduled hour only (optimization).
            # It is the slot's contextual hour, the one the anticipation and sensor read.
            if anticipation_data and anticipation_data.get("next_schedule_time") is not None:
                next_schedule_time = anticipation_data.get("next_schedule_time")
                if next_schedule_time:
                    scheduled_hour = contextual_hour(next_schedule_time)
                    try:
                        contextual_lhs = await self._lhs_manager.get_learned_contextual_lhs(
                            scheduled_hour
                        )
                        if contextual_lhs is None:
                            self._contextual_lhs_cache.pop(scheduled_hour, None)
                        else:
                            self._contextual_lhs_cache[scheduled_hour] = contextual_lhs
                            _LOGGER.debug(
                                "Updated contextual LHS cache: hour %d = %.2f °C/h",
                                scheduled_hour,
                                contextual_lhs,
                            )
                    except Exception as exc:  # noqa: BLE001
                        _LOGGER.debug("Failed to update contextual LHS cache: %s", exc)

        # Fire event for sensors
        if anticipation_data:
            # Always publish complete structure with None values for missing data
            anticipated_start = anticipation_data.get("anticipated_start_time")
            next_schedule = anticipation_data.get("next_schedule_time")

            event_data = {
                "entry_id": self._device_id,
                "anticipated_start_time": anticipated_start.isoformat()
                if anticipated_start
                else None,
                "next_schedule_time": next_schedule.isoformat() if next_schedule else None,
                "next_target_temperature": anticipation_data.get("next_target_temperature"),
                "anticipation_minutes": anticipation_data.get("anticipation_minutes"),
                "current_temp": anticipation_data.get("current_temp"),
                "learned_heating_slope": anticipation_data.get("learned_heating_slope"),
                "confidence_level": anticipation_data.get("confidence_level"),
                "prediction_confidence": anticipation_data.get("prediction_confidence"),
                "scheduler_entity": anticipation_data.get("scheduler_entity", ""),
                "humidity": anticipation_data.get("humidity"),
                "cloud_coverage": anticipation_data.get("cloud_coverage"),
                "scheduler_blocked": anticipation_data.get("scheduler_blocked", False),
                "blocked_schedulers": anticipation_data.get("blocked_schedulers", []),
            }
            self.hass.bus.async_fire(
                f"{DOMAIN}_anticipation_calculated",
                event_data,
            )

    async def async_relearn(self, scope: RelearnScope) -> None:
        """Learn again from the recorder history, after forgetting what the scope says.

        The one operation behind a learning reset, a change of learning mode (#351) and the
        recovery of lost cycles (#352).

        After a reset the sensor-facing caches held here must be dropped too, otherwise
        sensors keep showing the old learned values until restart. They are refreshed
        even when part of the reset failed, so sensors show what is really stored; the
        error is then raised to the caller. The extraction runs in the background.

        Args:
            scope: What to forget first.

        Raises:
            LearningResetError: If some learned data could not be cleared.
        """
        _LOGGER.debug("Entering HeatingApplication.async_relearn(scope=%s)", scope.value)
        if self._orchestrator is None:
            return

        try:
            async with self._learning_lock:
                await self._forget(self._orchestrator, scope)
        finally:
            # Outside the lock: the extraction runs in the background and its
            # completion path must not wait on the reset. Also after a partial reset:
            # only days no longer marked as explored are read.
            await self.async_initialize_cycle_extraction(whole_history=True)

        _LOGGER.info(
            "[%s] Relearning from the recorder history (forgotten first: %s)",
            self._device_id,
            scope.value,
        )
        _LOGGER.debug("Exiting HeatingApplication.async_relearn()")

    async def _forget(self, orchestrator: HeatingOrchestrator, scope: RelearnScope) -> None:
        """Forget what a relearning starts without, and refresh the sensors if it shows."""
        if scope is RelearnScope.HISTORY:
            if self._heating_cycle_manager is not None:
                await self._heating_cycle_manager.forget_explored_history()
            return
        try:
            await orchestrator.reset_all_learning_data(
                device_id=self._device_id, keep_arrivals=scope is RelearnScope.CYCLES
            )
            # The cooling does not depend on how heating cycles are detected (#351)
            if scope is RelearnScope.EVERYTHING and self._cooling is not None:
                await self._cooling.reset()
        finally:
            await self._refresh_after_reset()

    async def _refresh_after_reset(self) -> None:
        """Reload sensor-facing caches from the managers and force a sensor refresh."""
        self._lhs_cache = DEFAULT_LEARNED_SLOPE
        self._contextual_lhs_cache = {}
        await self.refresh_caches()

        try:
            remaining_dead_time = await self.get_current_dead_time()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Failed to read dead time after reset", exc_info=True)
            remaining_dead_time = None
        self._fire_dead_time_updated_event(remaining_dead_time)

        if self._event_bridge is not None:
            self._event_bridge.request_forced_publish()

    def _on_extraction_complete(self) -> None:
        """Refresh sensors once a background extraction has updated the learned data.

        The extraction recalculates the global and contextual LHS in storage, but
        the sensors read the caches held here; without reloading them the sensors
        kept showing the old values (2.0 after a reset) until Home Assistant restarted.
        """
        self.hass.async_create_task(self._refresh_caches_and_publish())

    async def _refresh_caches_and_publish(self) -> None:
        """Reload the LHS caches, then recalculate and publish so sensors read them."""
        await self.refresh_caches()
        # Forced: an unchanged anticipation would otherwise be dropped as a duplicate
        # and the LHS sensors, which only refresh on that event, would stay stale.
        if self._event_bridge is not None:
            self._event_bridge.request_forced_publish()

    def _fire_dead_time_updated_event(self, learned_dead_time: float | None) -> None:
        """Publish an event when learned dead time is persisted (None after a reset)."""
        _LOGGER.debug(
            "Publishing dead time update for entry_id=%s: %s minutes",
            self._device_id,
            learned_dead_time,
        )
        self.hass.bus.async_fire(
            EVENT_DEAD_TIME_UPDATED,
            {
                "entry_id": self._device_id,
                "learned_dead_time": learned_dead_time,
            },
        )

    def _fire_cooling_updated_event(self) -> None:
        """Tell the sensor that what the room learned of its cooling changed (#332)."""
        self.hass.bus.async_fire(EVENT_COOLING_UPDATED, {"entry_id": self._device_id})

    @property
    def cooling_report(self) -> CoolingReport | None:
        """How the room cools once its heater stopped; None until loaded (#332)."""
        return self._cooling.report if self._cooling is not None else None

    def get_window_sensor(self) -> str | None:
        """The window sensor that ends a cooling period, if the thermostat has one (#332)."""
        return find_window_sensor(self.hass, self._climate_id)

    async def refresh_caches(self) -> None:
        """Refresh the global and contextual LHS caches used by sensors.

        Called whenever learned data changes outside the coordinator's
        async_update path (cycle extraction, learning reset, LHS update).
        """
        if self._lhs_manager is None:
            return
        try:
            # Reload cached global LHS value
            self._lhs_cache = await self._lhs_manager.get_global_lhs()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Failed to refresh LHS cache", exc_info=True)
        await self._load_contextual_lhs_cache()

    @property
    def learning_insights(self) -> LearningInsightsUseCase | None:
        """What the instance learned and from which cycles; None until loaded (#329)."""
        return self._learning_insights

    @property
    def learning_mode(self) -> CycleDetectionMode:
        """The cycle detection mode the device learns from (#351)."""
        detector = self._cycle_detector
        return detector.mode if detector is not None else DEFAULT_LEARNING_DETECTION_MODE

    async def async_set_learning_mode(self, mode: CycleDetectionMode) -> bool:
        """Learn from another cycle detection mode, relearning from the recorder (#351).

        Returns:
            True if the mode changed; False if the device already learned from it.

        Raises:
            RuntimeError: If the device is not loaded.
            ValueError: If the mode cannot be detected on this device.
        """
        if self._learning_mode_choice is None:
            raise RuntimeError("The device is not loaded")
        return await self._learning_mode_choice.choose(mode)

    @property
    def cycle_detection(self) -> CompareCycleDetectionUseCase | None:
        """Compares the cycle detection modes on a period of the recorder (#351)."""
        return self._cycle_detection

    @property
    def cycle_exclusions(self) -> ManageCycleExclusionsUseCase | None:
        """Changes which cycles are learned from; None until loaded (#329)."""
        return self._cycle_exclusions

    # Sensor accessors (synchronous for sensor entities)

    def get_learned_heating_slope(self) -> float:
        """Get cached global LHS for sensors."""
        return self._lhs_cache

    def get_contextual_learned_heating_slope(self, hour: int) -> float | None:
        """Get the learned contextual LHS for a specific hour (from cache).

        Only values actually learned for the hour are returned. There is
        deliberately no fallback to the global LHS: the contextual sensor must
        show unknown rather than present the global slope as hour-specific
        (#226). Anticipation does its own fallback via LhsLifecycleManager.

        Args:
            hour: Hour of day (0-23)

        Returns:
            Learned contextual LHS for the hour, or None if none was learned
        """
        return self._contextual_lhs_cache.get(hour)

    def is_ihp_enabled(self) -> bool:
        """Get IHP enabled state."""
        return self._ihp_enabled

    async def set_ihp_enabled(self, enabled: bool) -> None:
        """Set IHP enabled state.

        Args:
            enabled: True to enable IHP preheating, False to disable
        """
        _LOGGER.info("Setting IHP enabled state to: %s", enabled)
        self._ihp_enabled = enabled

        # Persist state to config entry if available
        # Note: async_update_options() listener handles the state application (cancel or reschedule)
        if self._config_entry:
            new_options = dict(self._config_entry.options) if self._config_entry.options else {}
            new_options[CONF_IHP_ENABLED] = enabled
            self.hass.config_entries.async_update_entry(self._config_entry, options=new_options)

    def get_device_id(self) -> str:
        """Get device identifier (config entry ID)."""
        return self._device_id

    def get_climate_entity(self) -> str:
        """Get VTherm entity ID."""
        return self._climate_id

    def get_scheduler_entities(self) -> list[str]:
        """Get scheduler entity IDs."""
        return self._scheduler_ids[:]

    def is_auto_learning_enabled(self) -> bool:
        """Check if auto-learning is enabled.

        Returns:
            True if auto_learning is enabled in configuration
        """
        return self._auto_learning

    async def get_current_dead_time(self) -> float | None:
        """Get the current learned dead time value.

        Returns the dead time value persisted from auto-learning.

        Returns:
            Dead time in minutes, or None if not yet learned
        """
        _LOGGER.debug("Entering get_current_dead_time")

        if not self._lhs_storage:
            _LOGGER.debug("No LHS storage available")
            return None

        learned_dead_time = await self._lhs_storage.get_learned_dead_time()
        _LOGGER.debug("Exiting get_current_dead_time: result=%s", learned_dead_time)
        return learned_dead_time

    async def get_effective_dead_time(self) -> float:
        """Get the effective dead time for heating predictions.

        Returns either the auto-learned value or the user-configured value
        depending on the auto_learning configuration flag.

        Returns:
            Dead time in minutes (configured value or learned value)
        """
        _LOGGER.debug(
            "Entering get_effective_dead_time: auto_learning=%s, configured=%.1f",
            self._auto_learning,
            self._dead_time_minutes,
        )

        if self._auto_learning:
            # Use learned value if available, fall back to configured
            learned_dead_time = await self.get_current_dead_time()
            if learned_dead_time is not None:
                _LOGGER.debug(
                    "Exiting get_effective_dead_time: using learned value=%.1f",
                    learned_dead_time,
                )
                return learned_dead_time

        # Fall back to configured value (either auto_learning=False or no learned value yet)
        _LOGGER.debug(
            "Exiting get_effective_dead_time: using configured value=%.1f",
            self._dead_time_minutes,
        )
        return self._dead_time_minutes

    async def async_cleanup(self) -> None:
        """Cleanup coordinator resources.

        Cancels timers, stops cycle extraction, and cleanup event bridge.
        Called when coordinator is being unloaded.
        """
        _LOGGER.debug("Cleaning up coordinator: device_id=%s", self._device_config.device_id)

        try:
            # Cancel the anticipation timer: it is registered with HA and would
            # otherwise fire for this unloaded instance after a reload
            if self._orchestrator:
                await self._orchestrator.cancel_pending_anticipation()
                _LOGGER.debug("Anticipation timer cancelled")

            # Clean up event bridge first (cancels pending tasks)
            if self._event_bridge:
                await self._event_bridge.async_cleanup()
                _LOGGER.debug("Event bridge cleanup completed")

            # Stop cycle extraction and cancel timer
            if self._heating_cycle_manager:
                await self._heating_cycle_manager.cancel()
                _LOGGER.debug("Cycle extraction cancelled")

        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.warning("Error during cleanup: %s", err, exc_info=True)
