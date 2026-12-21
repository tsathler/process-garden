extends SnapshotClient
class_name SignalsClient

signal signals_received(signals_by_identity: Dictionary)

const SignalsParserScript = preload("res://scripts/signals_parser.gd")
const SNAPSHOT_SUFFIX := "/v1/snapshot"
const SIGNALS_SUFFIX := "/v1/signals"

@export_range(0.0, 5.0, 0.1) var initial_delay_seconds := 0.5

var _delay_timer: Timer


func _init() -> void:
	endpoint_url = "http://127.0.0.1:8765/v1/signals"


func _ready() -> void:
	super._ready()
	_poll_timer.stop()
	_delay_timer = Timer.new()
	_delay_timer.one_shot = true
	_delay_timer.wait_time = maxf(initial_delay_seconds, 0.05)
	_delay_timer.timeout.connect(_on_initial_delay_timeout)
	add_child(_delay_timer)
	if _polling_enabled and _endpoint_is_valid:
		_delay_timer.start()


func _exit_tree() -> void:
	if _delay_timer != null:
		_delay_timer.stop()
	super._exit_tree()


func set_polling_enabled(enabled: bool) -> void:
	_polling_enabled = enabled
	if _poll_timer == null or _delay_timer == null:
		return
	if enabled:
		if _endpoint_is_valid:
			_delay_timer.start()
	else:
		_delay_timer.stop()
		_poll_timer.stop()
		if _request_active:
			_http_request.cancel_request()
			_request_active = false


func set_endpoint_from_snapshot_url(snapshot_url: String) -> bool:
	if not snapshot_url.ends_with(SNAPSHOT_SUFFIX):
		return false
	return set_endpoint_url(snapshot_url.trim_suffix(SNAPSHOT_SUFFIX) + SIGNALS_SUFFIX)


func _on_initial_delay_timeout() -> void:
	if not _polling_enabled or not _endpoint_is_valid:
		return
	_poll_timer.start()
	_request_snapshot()


func _should_auto_request() -> bool:
	return false


func _expected_suffix() -> String:
	return SIGNALS_SUFFIX


func _handle_body(body: PackedByteArray) -> Dictionary:
	var parsed: Dictionary = SignalsParserScript.parse_body(body)
	if parsed["ok"]:
		signals_received.emit(parsed["signals"])
	return parsed
