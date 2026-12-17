"""Small exception hierarchy shared by the backend."""


class WatermarkError(RuntimeError):
    """An expected, user-facing error. Its message is safe to show in the UI."""


class MediaError(WatermarkError):
    """Unsupported/corrupt/over-limit media."""


class MaskError(WatermarkError):
    """The supplied mask is invalid."""


class ModelNotReadyError(WatermarkError):
    """The learned inpainting weights or runtime are unavailable."""


class JobCancelled(Exception):
    """Raised inside a job when the user requested cancellation."""
