"""Prices for a tiny shop."""


def total(cart):
    """Add up a cart.

    Args:
        cart: a dict with "items", a list of (price, quantity) pairs

    Returns:
        The total price.
    """
    return sum(price * quantity for price, quantity in cart["items"])
