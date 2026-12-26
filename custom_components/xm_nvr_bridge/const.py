"""Constants."""

from homeassistant.const import Platform

DOMAIN = "xm_nvr_bridge"
DEFAULT_PORT = 8099
DEFAULT_RTSP_PORT = 8554
CONF_RTSP_PORT = "rtsp_port"
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
