"""
Data models and Enums for vMix broadcast automation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Any, Optional, Union
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TaskStatus(str, Enum):
    """
    Status of an automation task lifecycle in broadcast operations.
    """
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class FunctionMetadata:
    """
    Metadata defining parameter support requirements for a vMix function.
    """
    supports_input: bool = False
    supports_duration: bool = False


# Parameter support registry for standard vMix functions
FUNCTION_METADATA: dict[str, FunctionMetadata] = {
    # Global commands (no Input, no Duration)
    "StartRecording": FunctionMetadata(supports_input=False, supports_duration=False),
    "StopRecording": FunctionMetadata(supports_input=False, supports_duration=False),
    "StartStreaming": FunctionMetadata(supports_input=False, supports_duration=False),
    "StopStreaming": FunctionMetadata(supports_input=False, supports_duration=False),
    "OverlayInput1Out": FunctionMetadata(supports_input=False, supports_duration=False),
    "OverlayInput2Out": FunctionMetadata(supports_input=False, supports_duration=False),

    # Commands with only Input (no Duration)
    "QuickPlay": FunctionMetadata(supports_input=True, supports_duration=False),
    "Cut": FunctionMetadata(supports_input=True, supports_duration=False),
    "OverlayInput1In": FunctionMetadata(supports_input=True, supports_duration=False),
    "OverlayInput2In": FunctionMetadata(supports_input=True, supports_duration=False),

    # Commands with Input and Duration
    "Fade": FunctionMetadata(supports_input=True, supports_duration=True),
}


def get_function_metadata(function: Union[VMixFunction, str]) -> FunctionMetadata:
    """
    Retrieve parameter support metadata for a vMix function name or enum.
    """
    if isinstance(function, VMixFunction):
        name = function.value
    else:
        name = str(function).strip()

    # Exact match
    if name in FUNCTION_METADATA:
        return FUNCTION_METADATA[name]

    # Case-insensitive match
    lower_name = name.lower()
    for key, meta in FUNCTION_METADATA.items():
        if key.lower() == lower_name:
            return meta

    # Known transitions support both Input and Duration
    transitions = {"fade", "zoom", "wipe", "slide", "fly", "crosszoom", "flyrotate", "cube", "cubezoom"}
    if lower_name in transitions:
        return FunctionMetadata(supports_input=True, supports_duration=True)

    # Default for custom commands: allow input target
    return FunctionMetadata(supports_input=True, supports_duration=False)


class VMixFunction(str, Enum):
    """
    Standard vMix API functions commonly used in live production automation.
    Supports both UPPER_SNAKE and ExactCase member access.
    """
    # Standard naming
    START_STREAMING = "StartStreaming"
    STOP_STREAMING = "StopStreaming"
    START_RECORDING = "StartRecording"
    STOP_RECORDING = "StopRecording"
    QUICK_PLAY = "QuickPlay"
    CUT = "Cut"
    FADE = "Fade"
    OVERLAY_INPUT_1_IN = "OverlayInput1In"
    OVERLAY_INPUT_1_OUT = "OverlayInput1Out"
    OVERLAY_INPUT_2_IN = "OverlayInput2In"
    OVERLAY_INPUT_2_OUT = "OverlayInput2Out"

    # Aliases for exact function names requested in specifications
    StartStreaming = "StartStreaming"
    StopStreaming = "StopStreaming"
    StartRecording = "StartRecording"
    StopRecording = "StopRecording"
    QuickPlay = "QuickPlay"
    Cut = "Cut"
    Fade = "Fade"
    OverlayInput1In = "OverlayInput1In"
    OverlayInput1Out = "OverlayInput1Out"
    OverlayInput2In = "OverlayInput2In"
    OverlayInput2Out = "OverlayInput2Out"

    def __str__(self) -> str:
        return self.value

    @property
    def supports_input(self) -> bool:
        """Indicates whether this function accepts an Input target."""
        return get_function_metadata(self).supports_input

    @property
    def supports_duration(self) -> bool:
        """Indicates whether this function accepts a Duration transition parameter."""
        return get_function_metadata(self).supports_duration


_TIME_REGEX = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")


class VMixTask(BaseModel):
    """
    Represents an atomic vMix automation task scheduled for execution.
    """
    model_config = ConfigDict(
        use_enum_values=False,
        validate_assignment=True,
        arbitrary_types_allowed=True,
    )

    id: str = Field(
        default_factory=lambda: str(uuid4()),
        description="Unique task identifier (UUID4 format).",
    )
    trigger_time: str = Field(
        ...,
        description="Target execution time in 'HH:MM:SS' 24-hour broadcast format.",
    )
    function: Union[VMixFunction, str] = Field(
        ...,
        description="vMix API function to invoke (VMixFunction enum or custom function name).",
    )
    input_target: Optional[str] = Field(
        default=None,
        description="Input number, key GUID, or name targeted by the function.",
    )
    duration_ms: Optional[int] = Field(
        default=None,
        ge=0,
        description="Transition or action duration in milliseconds (e.g. for Fade).",
    )
    is_enabled: bool = Field(
        default=True,
        description="Flag indicating if the task is eligible for execution.",
    )
    status: TaskStatus = Field(
        default=TaskStatus.PENDING,
        description="Current lifecycle status of the task.",
    )
    error_message: Optional[str] = Field(
        default=None,
        description="Human-readable description of error if execution failed.",
    )

    @field_validator("trigger_time")
    @classmethod
    def validate_trigger_time(cls, value: str) -> str:
        if not isinstance(value, str) or not _TIME_REGEX.match(value.strip()):
            raise ValueError(
                f"trigger_time must be in valid 'HH:MM:SS' format (00:00:00 to 23:59:59), got: {value!r}"
            )
        return value.strip()

    @field_validator("function", mode="before")
    @classmethod
    def validate_function(cls, value: Any) -> Union[VMixFunction, str]:
        if isinstance(value, VMixFunction):
            return value
        if isinstance(value, str):
            trimmed = value.strip()
            # Match against known enum values or member names (case-insensitive)
            for member in VMixFunction:
                if trimmed.lower() == member.value.lower() or trimmed.lower() == member.name.lower():
                    return member
            # Return custom function string
            if trimmed:
                return trimmed
            raise ValueError("function string cannot be empty")
        raise ValueError(f"function must be a VMixFunction or str, got {type(value).__name__}")

    @field_validator("input_target", mode="before")
    @classmethod
    def validate_input_target(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        formatted = str(value).strip()
        return formatted if formatted else None

    @property
    def function_name(self) -> str:
        """
        Extract the string representation of the function suitable for vMix HTTP API queries.
        """
        if isinstance(self.function, VMixFunction):
            return self.function.value
        return str(self.function)

    @property
    def supports_input(self) -> bool:
        """Whether this task's function allows an Input parameter."""
        return get_function_metadata(self.function).supports_input

    @property
    def supports_duration(self) -> bool:
        """Whether this task's function allows a Duration parameter."""
        return get_function_metadata(self.function).supports_duration

    def to_api_params(self) -> dict[str, str]:
        """
        Build query parameter dictionary for vMix HTTP API call (?Function=...&Input=...&Duration=...).
        Filters out Input and Duration if they are not applicable to the function.
        """
        params: dict[str, str] = {"Function": self.function_name}
        meta = get_function_metadata(self.function)

        if meta.supports_input and self.input_target is not None:
            params["Input"] = str(self.input_target)
        if meta.supports_duration and self.duration_ms is not None:
            params["Duration"] = str(self.duration_ms)

        return params
