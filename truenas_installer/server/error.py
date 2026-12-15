import errno

__all__ = ["Error"]


class Error(Exception):
    def __init__(self, text, code=errno.EFAULT):
        self.text = text
        self.code = code
        super().__init__(self.text, self.code)
