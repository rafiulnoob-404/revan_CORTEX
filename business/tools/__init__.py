"""Business (Facebook) tools.

Importing this package registers the tools with the common registry (shared/tools/base.py):
the 6 Facebook tools, the customer-memory tools and the order tools.
shared/modules.py imports it automatically because business/module.json lists it, so every agent
(Revan, Orion and any future one) gets these tools without any list to edit.
"""
from .fb_read_rules import fb_read_rules  # noqa: F401
from .fb_search_products import fb_search_products  # noqa: F401
from .fb_send_reply import fb_send_reply  # noqa: F401
from .fb_send_image import fb_send_image  # noqa: F401
from .fb_get_status import fb_get_status  # noqa: F401
from .fb_get_chat import fb_get_chat  # noqa: F401
from .customer_memory import (get_customer_memory, get_recent_chats, update_customer_memory,  # noqa: F401
                              set_customer_terms, find_customer)
from .order_tools import place_order, fb_set_order_status  # noqa: F401
from .csv_tools import csv_read_rows  # noqa: F401
from .fb_page_tools import fb_get_feed, fb_get_comments, fb_create_post, fb_comment  # noqa: F401

FB_TOOL_NAMES = ["fb_read_rules", "fb_search_products", "fb_send_reply", "fb_send_image", "fb_get_status", "fb_get_chat",
                 "get_customer_memory", "get_recent_chats", "update_customer_memory", "set_customer_terms", "find_customer",
                 "place_order", "fb_get_orders", "fb_set_order_status", "csv_read_rows", "scan_image",
                 "fb_get_feed", "fb_get_comments", "fb_create_post", "fb_comment"]
