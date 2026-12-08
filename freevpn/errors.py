class VPNError(Exception):
    """Public stable error code, never a remote response or credential."""

    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status
