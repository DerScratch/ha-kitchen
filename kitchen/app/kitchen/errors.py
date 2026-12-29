"""Errors with a message meant for the person or the AI using the app."""


class KitchenError(ValueError):
    """The request can't be carried out. The message says why and what to do."""


class NotFoundError(KitchenError):
    """The item, recipe or stock entry does not exist."""
