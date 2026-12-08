from datetime import datetime, UTC

from mcp_server.server import mcp

@mcp.tool()
def get_current_UTC_timestamp() -> float:
    """
    Retrieves the current time as a UTC timestamp.
    """
    return datetime.now(UTC).timestamp()


@mcp.tool()
def get_current_datetime_timestamp(timezone: str) -> datetime:
    """
    Retrieves the current datetime in the specified timezone.
    """
    return datetime.now(UTC).astimezone(timezone)