class DoneProofError(Exception):
    """Configuration or environment error (CLI exit code 3)."""


class ConfigError(DoneProofError):
    pass
