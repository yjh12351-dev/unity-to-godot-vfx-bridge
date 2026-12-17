# Porting a procedural material

Use only source you may adapt. Replace private names and paths with local symbols. Do not send assets, project files or private logs to a hosted service. These prompts are optional; the examples require no model access.

## Translation prompt

> Given a scalar field, its coordinate convention, texture encodings, UV range, time units and blend equation, isolate the field from the host pass. Return a Godot 4 spatial shader and a table of every converted expression. Keep masks linear and convert color exactly once. Specify front face, depth write, culling and premultiplication. Map `atan2(y,x)` to two-argument `atan(y,x)` and explain UV orientation. Bind an explicit simulation clock instead of wall time. For unsupported scene inputs, list the missing runtime contracts and stop; do not substitute images or invent engine behavior.

## Repair prompt

> Use a failing sample's time, layer, mask IoU, signed box delta, linear energy and per-channel errors. Identify one falsifiable cause. Give a minimal change to one factor, the expected sign of change and unaffected controls. Reject any plan that moves the camera, alters the reference, loosens a gate or masks missing geometry. Require the two native captures, all sample times and a new export smoke test before accepting the change.

For the original demos, `scripts/sync_shader.py` instead applies a deterministic source transform to a deliberately small field shared by HLSL and Godot. It is not a general ShaderGraph compiler.
