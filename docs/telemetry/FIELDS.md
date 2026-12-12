# Telemetry feed: every field we know of

Every piece of data the game's local telemetry feed (`127.0.0.1:2942`) can send,
taken from the two schemas in this folder:

* `sc_telemetry_LIVE_4.10.201.48085.proto` (LIVE 4.10)
* `sc_telemetry_PTU_5.0.203.55743.proto` (PTU 5.0.203)

PTU 5.0.204.2578 (checked 2026-12-08), 5.0.204.23110 (changelist
13392454, checked 2026-12-10), 5.0.204.35660 (changelist 13405004,
checked 2026-12-11) and 5.0.204.47090 (changelist 13416434, checked
2026-12-12) have exactly the same schema as
5.0.203: no fields or calls added, removed or changed.

**This is the schema, not observed data.** The feed was off in PTU 5.0.203
when we tested (see `../TELEMETRY_IDEAS.md`, section 5), so we have never seen
real values. What a field holds is read from its name. Whether it is filled in,
how often, and what the text looks like are still to be checked in game.

To refresh after a new build: dump the schema with `dump_sc_schema.py`, then
`python -I list_fields.py <LIVE.proto> <PTU.proto>` prints the table rows below.

## What the cargo ticker would use

| Field | Use |
|---|---|
| `actor.state.location.hierarchy[]` (`id`, `display_name`) | Where you are, as a list from big to small (system, planet, station, ...). The ticker switches to the stop whose station is in this list. |
| `actor.state.location.armistice_zone` | Extra hint that you're at a station or landing zone. |
| `vehicle.state.quantum_travel.state` | ALIGNING / TRAVELING: "jumping to ..." on the ticker. |
| `vehicle.state.quantum_travel.destination` (`id`, `display_name`) | Which stop you're jumping to, before you arrive. |
| `vehicle.state.quantum_travel.eta_seconds` | Time to arrival, if we want it on the panel. |
| `vehicle.state.flight.state.is_landed` | Landed vs flying, to tell arrived from passing through. |
| `actor.state.tracked_contract.details` (`contract_id`, `title`, `current_objective.text`, `objectives_completed/total`, `ends_at_unix_ms`) | Progress and deadline of the **one tracked** contract only. A cross-check on the log, not a replacement. |

**Are place names readable?** The schema gives each place two strings: `id`
(probably an internal name like the log's `Stanton1_Lorville`) and
`display_name` (by its name, the text the game shows you). If `display_name`
is filled in, it should match station names like "Port Tressler" closely.
That's a guess from the field names until the feed is back on. Open questions
are in `../TELEMETRY_IDEAS.md`, section 5.

**Not in the feed:** which cargo is aboard, SCU loaded or delivered, other
contracts than the tracked one. Delivery progress still comes from Game.log
("New Objective: Deliver n/m SCU ...").

## How the feed is called

| Call | In | What it does |
|---|---|---|
| `TelemetryStream` | LIVE 4.10, 5.0 PTU | Read-only stream of frames (the table below). |
| `ListTriggerableActions` | 5.0 PTU only | Lists actions the next call can fire: `action_name`, `category`, `holdable`. |
| `TriggerGameAction(action_name, hold_ms)` | 5.0 PTU only | Fires a game action. Answers OK, UNKNOWN_ACTION, MAP_INACTIVE, RATE_LIMITED, FAILED, HOLD_NOT_ALLOWED or FILTERED. Ground rules in `../TELEMETRY_IDEAS.md` apply (cargo planner never calls it). |

## Every field in a frame

Paths start at the frame (`TelemetryStreamResponse`). `[]` means a list.
"(optional)" means the game may leave it out. "In" says which schema has it.

| Field | Type | In | Values |
|---|---|---|---|
| `header.sequence` | uint64 | 5.0 PTU only |  |
| `header.game_time_unix_ms` | int64 | 5.0 PTU only |  |
| `vehicle.state.name` | string | both |  |
| `vehicle.state.class_name` | string | both |  |
| `vehicle.state.manufacturer` | string | both |  |
| `vehicle.state.type` | VehicleType | both | SPACESHIP, GROUND, GRAVLEV, BOAT |
| `vehicle.state.lights_enabled` | bool | both |  |
| `vehicle.state.doors.open_state` | DoorOpenState | both | OPENED, CLOSED |
| `vehicle.state.doors.lock_state` | DoorLockState | both | UNLOCKED, LOCKED |
| `vehicle.state.annunciators.pwr` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.wpn` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.thr` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.shld` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.cool` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.qdrv` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.radr` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.prox` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.hit` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.annunciators.misl` | AnnunciatorState | both | NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON |
| `vehicle.state.flight.state.is_landed` | bool | both |  |
| `vehicle.state.flight.state.gear` | VehicleComponentDeploymentState (optional) | both | RETRACTED, DEPLOYING, DEPLOYED, RETRACTING |
| `vehicle.state.flight.state.vtol` | VehicleComponentDeploymentState (optional) | both | RETRACTED, DEPLOYING, DEPLOYED, RETRACTING |
| `vehicle.state.flight.state.transformation` | VehicleComponentDeploymentState (optional) | both | RETRACTED, DEPLOYING, DEPLOYED, RETRACTING |
| `vehicle.state.flight.settings.ifcs_coupled.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_coupled.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_esp.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_esp.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_gravity_compensation.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_gravity_compensation.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_g_safe.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_g_safe.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_cruise_mode.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_cruise_mode.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_spacebreak_enables_boost` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_speed_limiter.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_speed_limiter.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_proximity_assist.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_proximity_assist.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_proximity_assist_landing.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_proximity_assist_landing.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_stability.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_stability.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_core.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_core.active` | bool | both |  |
| `vehicle.state.flight.settings.advanced_hud_enabled_scm` | bool | both |  |
| `vehicle.state.flight.settings.advanced_hud_enabled_nav` | bool | both |  |
| `vehicle.state.flight.settings.advanced_hud_labels` | bool | both |  |
| `vehicle.state.flight.settings.course_prediction` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_wind_compensation.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_wind_compensation.active` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_g_safe_disabled_by_boost` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_command_behaviour.enabled` | bool | both |  |
| `vehicle.state.flight.settings.ifcs_command_behaviour.active` | bool | both |  |
| `vehicle.state.flight.settings.flight_light_amplification` | bool | both |  |
| `vehicle.state.flight.instruments.speed` | float | both |  |
| `vehicle.state.flight.instruments.hydrogen_fuel` | float | both |  |
| `vehicle.state.flight.instruments.quantum_fuel` | float (optional) | both |  |
| `vehicle.state.flight.instruments.g_meter.current` | float | both |  |
| `vehicle.state.flight.instruments.g_meter.max` | float | both |  |
| `vehicle.state.flight.instruments.boost.engaged` | bool | both |  |
| `vehicle.state.flight.instruments.boost.output` | float | both |  |
| `vehicle.state.flight.instruments.boost.reserves` | float | both |  |
| `vehicle.state.flight.instruments.boost.critical` | bool | both |  |
| `vehicle.state.flight.instruments.altitude` | float (optional) | both |  |
| `vehicle.state.flight.instruments.radar_altitude` | float | both |  |
| `vehicle.state.flight.instruments.vertical_speed_indicator` | float | both |  |
| `vehicle.state.flight.instruments.atmospheric_density` | float | both |  |
| `vehicle.state.flight.instruments.heading` | float | both |  |
| `vehicle.state.power.powerplants` | bool | both |  |
| `vehicle.state.power.engines` | bool | both |  |
| `vehicle.state.power.weapons` | bool | both |  |
| `vehicle.state.power.coolers` | bool | both |  |
| `vehicle.state.power.life_support` | bool | both |  |
| `vehicle.state.power.gravity_generators` | bool | both |  |
| `vehicle.state.power.sensors` | bool | both |  |
| `vehicle.state.power.shield_generators` | bool | both |  |
| `vehicle.state.power.shield_emitters` | bool | both |  |
| `vehicle.state.shields.level` | float | 5.0 PTU only |  |
| `vehicle.state.shields.faces[]` | float | 5.0 PTU only |  |
| `vehicle.state.health` | float (optional) | 5.0 PTU only |  |
| `vehicle.state.master_mode.mode` | VehicleMasterMode | 5.0 PTU only | NAVIGATION, SCM, STEALTH |
| `vehicle.state.master_mode.spooled` | bool | 5.0 PTU only |  |
| `vehicle.state.quantum_travel.state` | QuantumTravelState | 5.0 PTU only | OFF, IDLE, ALIGNING, TRAVELING, COOLDOWN |
| `vehicle.state.quantum_travel.spool_ratio` | float | 5.0 PTU only |  |
| `vehicle.state.quantum_travel.calibration_ratio` | float | 5.0 PTU only |  |
| `vehicle.state.quantum_travel.destination.id` | string | 5.0 PTU only |  |
| `vehicle.state.quantum_travel.destination.display_name` | string | 5.0 PTU only |  |
| `vehicle.state.quantum_travel.eta_seconds` | float (optional) | 5.0 PTU only |  |
| `vehicle.state.quantum_travel.remaining_distance_m` | double (optional) | 5.0 PTU only |  |
| `weapons.settings.fallback_convergence_distance` | bool | both |  |
| `weapons.settings.magnified_ui` | bool | both |  |
| `weapons.settings.precision_lines` | bool | both |  |
| `weapons.settings.staggered_fire` | bool | both |  |
| `weapons.settings.use_lag_pips` | bool | both |  |
| `weapons.settings.use_single_pips` | bool | both |  |
| `weapons.settings.use_fading_pips` | bool | both |  |
| `weapons.settings.gimbals_locked` | bool | both |  |
| `weapons.preset_index` | uint32 | both |  |
| `weapons.preset_name` | string | both |  |
| `weapons.weapons[].name` | string | both |  |
| `weapons.weapons[].is_powered` | bool | both |  |
| `weapons.weapons[].ready_to_fire` | bool | both |  |
| `weapons.weapons[].contained_in_preset` | bool | both |  |
| `weapons.countermeasures[].type` | CountermeasureType | both | DECOY, NOISE |
| `weapons.countermeasures[].amount` | uint32 | both |  |
| `events.events[].type` | GameEventType | both | ACTOR_SPAWN, ACTOR_DEAD, ACTOR_ENTER_SEAT, ACTOR_LEAVE_SEAT, ACTOR_RESPAWN, ACTOR_DOWNED |
| `actor.vitals.health.current` | float | both |  |
| `actor.vitals.health.max` | float | both |  |
| `actor.vitals.oxygen.current` | float | both |  |
| `actor.vitals.oxygen.max` | float | both |  |
| `actor.vitals.hunger.current` | float | both |  |
| `actor.vitals.hunger.max` | float | both |  |
| `actor.vitals.thirst.current` | float | both |  |
| `actor.vitals.thirst.max` | float | both |  |
| `actor.vitals.body_temperature.current` | float | both |  |
| `actor.vitals.body_temperature.max` | float | both |  |
| `actor.vitals.heart_rate` | float | both |  |
| `actor.vitals.gravity` | float | both |  |
| `actor.vitals.pressure` | float | both |  |
| `actor.vitals.intoxication_level` | int32 | both |  |
| `actor.state.locomotion` | ActorLocomotionState | both | ON_FOOT, EVA, SEATED |
| `actor.state.crew_role` | ActorCrewRole | both | PILOT, GUNNER, CREW |
| `actor.state.seat_name` | string | both |  |
| `actor.state.uec_balance` | int64 | both |  |
| `actor.state.operator_mode` | ActorOperatorMode (optional) | 5.0 PTU only | INACTIVE, FLIGHT, COMBAT, TURRET, MISSILE, SCANNING, MINING, QUANTUM_NAVIGATION, REFUEL, SALVAGE |
| `actor.state.location.hierarchy[].id` | string | 5.0 PTU only |  |
| `actor.state.location.hierarchy[].display_name` | string | 5.0 PTU only |  |
| `actor.state.location.jurisdiction.id` | string | 5.0 PTU only |  |
| `actor.state.location.jurisdiction.display_name` | string | 5.0 PTU only |  |
| `actor.state.location.armistice_zone` | bool | 5.0 PTU only |  |
| `actor.state.tracked_contract.revision` | uint32 | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.contract_id` | string | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.title` | string | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.giver_name` | string | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.current_objective.text` | string | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.objectives_completed` | uint32 | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.objectives_total` | uint32 | 5.0 PTU only |  |
| `actor.state.tracked_contract.details.ends_at_unix_ms` | int64 (optional) | 5.0 PTU only |  |
| `actor.state.crime_stat` | uint32 | 5.0 PTU only |  |
| `actor.state.player_name` | string | 5.0 PTU only |  |
| `actor.environment.external_temperature` | float | both |  |
| `actor.environment.ambient_radiation_rate` | float | both |  |
| `actor.environment.breathable_atmosphere` | bool | both |  |
| `force_feedback.angular.x.resistance` | float | both |  |
| `force_feedback.angular.x.damping` | float | both |  |
| `force_feedback.angular.y.resistance` | float | both |  |
| `force_feedback.angular.y.damping` | float | both |  |
| `force_feedback.angular.z.resistance` | float | both |  |
| `force_feedback.angular.z.damping` | float | both |  |
| `force_feedback.linear.x.resistance` | float | both |  |
| `force_feedback.linear.x.damping` | float | both |  |
| `force_feedback.linear.y.resistance` | float | both |  |
| `force_feedback.linear.y.damping` | float | both |  |
| `force_feedback.linear.z.resistance` | float | both |  |
| `force_feedback.linear.z.damping` | float | both |  |
| `force_feedback.gunfire` | float | both |  |
| `force_feedback.stick_shaker` | float | both |  |
| `turret.light_amplification` | bool | both |  |
| `game.state` | GameState | 5.0 PTU only | FRONT_END, LOADING, IN_GAME |
| `game.menu_open` | bool | 5.0 PTU only |  |
| `game.game_mode` | string | 5.0 PTU only |  |
| `game.debug.fps` | float | 5.0 PTU only |  |
| `game.debug.frame_time_ms` | float | 5.0 PTU only |  |
| `game.debug.main_thread_ms` | float | 5.0 PTU only |  |
| `game.debug.render_thread_ms` | float | 5.0 PTU only |  |
| `game.debug.gpu_ms` | float (optional) | 5.0 PTU only |  |
| `game.debug.vram.used_mb` | uint32 | 5.0 PTU only |  |
| `game.debug.vram.budget_mb` | uint32 | 5.0 PTU only |  |
| `game.debug.network.ping_ms` | float | 5.0 PTU only |  |
| `game.debug.network.packet_loss_percent` | float | 5.0 PTU only |  |
| `game.debug.network.bits_per_second_in` | uint32 | 5.0 PTU only |  |
| `game.debug.network.bits_per_second_out` | uint32 | 5.0 PTU only |  |
| `game.debug.server.fps` | float | 5.0 PTU only |  |
| `game.debug.server.min_frame_time_ms` | float | 5.0 PTU only |  |
| `game.debug.server.max_frame_time_ms` | float | 5.0 PTU only |  |
| `game.debug.server.hitch_count` | uint32 | 5.0 PTU only |  |
| `game.debug.universe_time_unix_ms` | int64 | 5.0 PTU only |  |
| `game.debug.shard_id` | string (optional) | 5.0 PTU only |  |
| `game.debug.shard_name` | string (optional) | 5.0 PTU only |  |
