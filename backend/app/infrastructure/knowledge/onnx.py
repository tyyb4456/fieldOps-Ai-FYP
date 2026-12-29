"""ONNX Runtime, without its reports to Microsoft (ADR 0016, decision 145).

The official builds send events about their use over HTTPS, and keep an ID of the computer
(``Privacy.md`` in the package). The text of a question is not in them, but we have promised that
nothing leaves the server (ADR 0014).

The variable has to be there before the library is loaded. So everybody imports it from here, and a
test looks for others.
"""

import os

os.environ["ORT_DISABLE_TELEMETRY"] = "1"

import onnxruntime

# For builds that do not know the variable.
onnxruntime.disable_telemetry_events()

__all__ = ["onnxruntime"]
