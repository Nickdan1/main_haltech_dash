import os
import sys
import time

from kivy.config import Config

# IMPORTANT: Config must be set BEFORE importing other Kivy modules.

# --- Raspberry Pi / Linux defaults ---
# You can force windowed mode (useful over SSH/VNC) with:
#   HALTECH_DASH_WINDOWED=1 HALTECH_DASH_WIDTH=1024 HALTECH_DASH_HEIGHT=600 python3 main.py
_windowed = os.environ.get("HALTECH_DASH_WINDOWED", "").strip().lower() in ("1", "true", "yes", "y")

if sys.platform == "darwin":
    # Mac preview mode
    Config.set("graphics", "fullscreen", 0)
    Config.set("graphics", "width", 1024)
    Config.set("graphics", "height", 600)
elif _windowed:
    Config.set("graphics", "fullscreen", 0)
    Config.set("graphics", "width", int(os.environ.get("HALTECH_DASH_WIDTH", "1024")))
    Config.set("graphics", "height", int(os.environ.get("HALTECH_DASH_HEIGHT", "600")))
else:
    # Default for Raspberry Pi / Linux
    Config.set("graphics", "fullscreen", "auto")

# Small Pi-friendly settings
Config.set("graphics", "show_cursor", 0)
Config.set("kivy", "exit_on_escape", 0)
Config.set("input", "mouse", "mouse,disable_multitouch")


# Optional: force demo mode on ANY platform:
#   HALTECH_DASH_DEMO=1 python3 main.py
_FORCE_DEMO = os.environ.get("HALTECH_DASH_DEMO", "").strip().lower() in ("1", "true", "yes", "y")

# Optional: turn on CAN debug prints:
#   HALTECH_CAN_DEBUG=1 python3 main.py
_CAN_DEBUG = os.environ.get("HALTECH_CAN_DEBUG", "").strip().lower() in ("1", "true", "yes", "y")

# CAN interface settings (SocketCAN)
_CAN_IFACE = os.environ.get("HALTECH_CAN_IFACE", "can0")
_CAN_BITRATE = int(os.environ.get("HALTECH_CAN_BITRATE", "1000000"))


from kivy.app import App
from kivy.uix.screenmanager import Screen
from kivy.properties import NumericProperty, StringProperty
from kivy.clock import Clock

from haltech_can import HaltechCANReader


class MainScreen(Screen):
    # Live data
    rpm = NumericProperty(0)

    # MAP is absolute (kPa). On the dash we show BOOST (psi gauge) derived from MAP.
    map_kpa = NumericProperty(0.0)
    boost_psi = NumericProperty(0.0)

    coolant_temp = NumericProperty(0.0)   # °C
    iat_temp = NumericProperty(0.0)       # °C

    tps = NumericProperty(0.0)            # %
    voltage = NumericProperty(0.0)        # V

    # UI state
    status_text = StringProperty("Starting...")
    flash_phase = NumericProperty(0.0)    # used for blinking warnings

    # Warning banner
    banner_text = StringProperty("READY")
    banner_level = NumericProperty(0)     # 0=none, 1=warn, 2=critical

    # Shift light thresholds (RPM)
    shift_start_rpm = NumericProperty(6500)
    shift_yellow_rpm = NumericProperty(7400)
    shift_red_rpm = NumericProperty(8000)
    shift_flash_rpm = NumericProperty(8500)

    # Safety thresholds (placeholder until tuner map is loaded)
    clt_warn_f = NumericProperty(210)
    clt_crit_f = NumericProperty(220)

    iat_warn_f = NumericProperty(140)
    iat_crit_f = NumericProperty(160)

    boost_warn_psi = NumericProperty(18)
    boost_crit_psi = NumericProperty(22)

    # Battery voltage thresholds (engine running)
    volt_warn_low = NumericProperty(12.0)
    volt_crit_low = NumericProperty(11.5)
    volt_warn_high = NumericProperty(14.8)
    volt_crit_high = NumericProperty(15.2)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        # Force demo mode on macOS (and allow env var override anywhere)
        use_dummy = _FORCE_DEMO or (sys.platform == "darwin")

        self.can_reader = HaltechCANReader(
            channel=_CAN_IFACE,
            bitrate=_CAN_BITRATE,
            use_dummy=use_dummy,
            debug=_CAN_DEBUG,
        )
        self.can_reader.start()

        # Update UI ~30 times per second
        Clock.schedule_interval(self.update_from_state, 1.0 / 30.0)

    @staticmethod
    def c_to_f(c):
        return c * 9.0 / 5.0 + 32.0

    def update_from_state(self, dt):
        state = self.can_reader.state

        self.rpm = state.rpm
        self.map_kpa = state.map_kpa

        # Use ECU baro if we have it; otherwise default to 101.3 kPa.
        baro_kpa = getattr(state, "baro_kpa", 101.3) or 101.3
        if baro_kpa < 50:
            baro_kpa = 101.3

        # Boost is gauge pressure. Clip to 0 so vacuum doesn't show as negative boost.
        self.boost_psi = max(0.0, (state.map_kpa - baro_kpa) * 0.1450377)

        self.coolant_temp = state.coolant_temp
        self.iat_temp = getattr(state, "iat_temp", 0.0)

        self.tps = state.tps
        self.voltage = state.voltage

        # advance flash phase for blinking (about 2 blinks per second)
        self.flash_phase = (self.flash_phase + dt * 4.0) % 2.0

        # Banner logic (coolant is top priority)
        self._update_banner()

        now = time.time()
        age = now - state.last_update if state.last_update else 999.0

        if age < 1.0:
            if self.can_reader.dummy:
                self.status_text = "Data OK (demo mode)"
            else:
                self.status_text = f"Data OK (CAN: {_CAN_IFACE})"
        else:
            self.status_text = "Waiting for CAN data..."

    def _update_banner(self):
        clt_f = self.c_to_f(self.coolant_temp)
        iat_f = self.c_to_f(self.iat_temp)

        # 1) COOLANT TEMP (top priority)
        if clt_f >= self.clt_crit_f:
            self.banner_text = "COOLANT TEMP CRITICAL"
            self.banner_level = 2
            return
        if clt_f >= self.clt_warn_f:
            self.banner_text = "COOLANT TEMP HIGH"
            self.banner_level = 1
            return

        # 2) OVERBOOST
        if self.boost_psi >= self.boost_crit_psi:
            self.banner_text = "OVERBOOST CRITICAL"
            self.banner_level = 2
            return
        if self.boost_psi >= self.boost_warn_psi:
            self.banner_text = "OVERBOOST"
            self.banner_level = 1
            return

        # 3) IAT HEAT SOAK
        if iat_f >= self.iat_crit_f:
            self.banner_text = "IAT TOO HOT"
            self.banner_level = 2
            return
        if iat_f >= self.iat_warn_f:
            self.banner_text = "IAT HEAT SOAK"
            self.banner_level = 1
            return

        self.banner_text = "READY"
        self.banner_level = 0


class HaltechDashApp(App):
    dash_font = StringProperty("Roboto")

    def build(self):
        # If you drop a font file next to main.py named digital.ttf, the dash will use it.
        if os.path.exists("digital.ttf"):
            self.dash_font = "digital.ttf"

        return MainScreen(name="main")


if __name__ == "__main__":
    HaltechDashApp().run()
