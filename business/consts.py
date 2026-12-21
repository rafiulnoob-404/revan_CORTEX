"""Plain constants shared by orders.py and the tool schemas (kept import-free so import order never matters)."""
STATUSES = ("new", "confirmed", "shipped", "delivered", "cancelled")
ZONES = ("inside_dhaka", "outside_dhaka", "express_dhaka")
PAYMENTS = ("cod", "advance")
