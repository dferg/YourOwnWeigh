"""Constants for the YourOwnWeigh integration."""

DOMAIN = "yourownweigh"

CONF_WEBHOOK_ID = "webhook_id"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_SCAN_INTERVAL = 300
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 86400

# The Readings API accepts this fixed user name with the Sync API password.
API_USERNAME = "reader"
