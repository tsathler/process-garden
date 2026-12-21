extends RefCounted
class_name SignalsParser

const SnapshotParserScript = preload("res://scripts/snapshot_parser.gd")
const ALLOWED_SIGNAL_KINDS := ["cpu_spike", "rss_growth"]


static func parse_body(body: PackedByteArray) -> Dictionary:
	if body.is_empty():
		return _failure("empty", "The signals response body is empty.")
	return parse_text(body.get_string_from_utf8())


static func parse_text(text: String) -> Dictionary:
	if text.is_empty():
		return _failure("empty", "The signals response body is empty.")

	var json := JSON.new()
	var parse_error := json.parse(text)
	if parse_error != OK:
		return _failure(
			"json",
			"Signals JSON parse error at line %d: %s"
			% [json.get_error_line(), json.get_error_message()]
		)
	return validate_data(json.get_data())


static func validate_data(value: Variant) -> Dictionary:
	if typeof(value) != TYPE_DICTIONARY:
		return _failure("signals", "Signals payload must be a JSON object.")

	var data: Dictionary = value
	if not SnapshotParserScript.is_integer(data.get("schema_version"), 0) or int(data["schema_version"]) != 1:
		return _failure("signals", "Unsupported signals schema_version; expected 1.")
	if not SnapshotParserScript.is_integer(data.get("sequence"), 1):
		return _failure("signals", "sequence must be a positive integer.")
	if typeof(data.get("processes")) != TYPE_ARRAY:
		return _failure("signals", "processes must be an array.")

	var signals_by_identity: Dictionary = {}
	var raw_processes: Array = data["processes"]
	for index in range(raw_processes.size()):
		var entry_value: Variant = raw_processes[index]
		if typeof(entry_value) != TYPE_DICTIONARY:
			return _failure("signals", "processes[%d] must be an object." % index)
		var entry: Dictionary = entry_value
		if not SnapshotParserScript.is_integer(entry.get("pid"), 0):
			return _failure("signals", "processes[%d].pid must be a non-negative integer." % index)
		var create_time: Variant = entry.get("create_time")
		if not SnapshotParserScript.is_number(create_time) or not is_finite(float(create_time)):
			return _failure("signals", "processes[%d].create_time must be finite." % index)
		var raw_score: Variant = entry.get("anomaly_score")
		if not SnapshotParserScript.is_number(raw_score) or not is_finite(float(raw_score)):
			return _failure("signals", "processes[%d].anomaly_score must be finite." % index)
		var score := float(raw_score)
		if score < 0.0 or score > 1.0:
			return _failure("signals", "processes[%d].anomaly_score must be between 0.0 and 1.0." % index)
		if typeof(entry.get("signals")) != TYPE_ARRAY:
			return _failure("signals", "processes[%d].signals must be an array." % index)

		var kinds: Array[String] = []
		var raw_signals: Array = entry["signals"]
		for signal_value in raw_signals:
			if typeof(signal_value) != TYPE_DICTIONARY:
				continue
			var kind_value: Variant = (signal_value as Dictionary).get("kind")
			if typeof(kind_value) != TYPE_STRING:
				continue
			var kind := str(kind_value)
			if ALLOWED_SIGNAL_KINDS.has(kind) and not kinds.has(kind):
				kinds.append(kind)

		var normalized := {
			"pid": int(entry["pid"]),
			"create_time": float(create_time),
		}
		var identity := SnapshotParserScript.identity_key(normalized)
		signals_by_identity[identity] = {
			"anomaly_score": score,
			"signal_kinds": kinds,
		}

	return {
		"ok": true,
		"sequence": int(data["sequence"]),
		"signals": signals_by_identity,
		"error": "",
		"category": "",
	}


static func _failure(category: String, message: String) -> Dictionary:
	return {"ok": false, "category": category, "error": message}
