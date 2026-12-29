"""Sensor for Rijkswaterstaat WaterInfo integration."""

from datetime import datetime as dt, timedelta, timezone
import logging

import ddlpy
from ddlpy.ddlpy import NoDataError as DdlpyNoDataError
import numpy as np
import pandas as pd
from scipy.signal import find_peaks, savgol_filter

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    ATTR_EXPECTED_TIME,
    ATTR_FORECAST,
    ATTR_LAST_CHECK,
    ATTR_LAST_DATA,
    ATTR_TIMES,
    ATTR_VALUES,
    CONST_COMP_CODE,
    CONST_COORD,
    CONST_DEVICE_UNIQUE,
    CONST_ENABLE,
    CONST_GROUP_CODE,
    CONST_LAT,
    CONST_LOC_CODE,
    CONST_LOC_NAME,
    CONST_LONG,
    CONST_MEAS_CODE,
    CONST_MEAS_DESCR,
    CONST_MEAS_NAME,
    CONST_PROCES_TYPE,
    CONST_PROP,
    CONST_SENSOR,
    CONST_SENSOR_UNIQUE,
    CONST_UNIT,
    DEFAULT_TIMEDELTA,
    DOMAIN,
    TIDE_SENSOR_CALCULATED,
    TIDE_SENSOR_FORECAST,
)

_LOGGER = logging.getLogger(__name__)

# Time between updating data from Webservice
SCAN_INTERVAL = timedelta(minutes=10)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Waterinfo sensor from a config entry."""
    client = hass.data[DOMAIN][entry.entry_id]
    devices = entry.data[CONST_SENSOR]

    sensors = []
    for device in devices:
        # if device[CONST_PROCES_TYPE] == 'meting':
        device[CONST_DEVICE_UNIQUE] = entry.entry_id
        device[CONST_LOC_CODE] = entry.data[CONST_LOC_CODE]
        sensor = WaterInfoMetingSensor(client, device)
        sensors.append(sensor)

    # Create the sensors.
    async_add_entities(sensors, update_before_add=True)


class WaterInfoMetingSensor(SensorEntity):
    """Defines a Waterinfo sensor."""

    _attr_attribution = "Rijkswaterstaat Waterinfo"
    _attr_has_entity_name = True
    _attr_translation_key = "waterinfo"

    def __init__(self, client: WaterInfoMetingSensor, entry: ConfigEntry) -> None:
        """Initialize a Waterinfo device."""

        # For backwards compatibilty added in version 1.1.0
        self._coord = ""
        self._parameter = ""

        if CONST_COORD in entry:
            self._coord = entry[CONST_COORD]

        if CONST_MEAS_DESCR in entry:
            self._parameter = entry[CONST_MEAS_DESCR]

        if entry[CONST_PROP] not in ["NVT", "NAP"]:
            self._attr_name = entry[CONST_MEAS_NAME] + " " + entry[CONST_PROP]
        else:
            self._attr_name = entry[CONST_MEAS_NAME]

        if entry[CONST_PROCES_TYPE] == "verwachting" and not entry[
            CONST_SENSOR_UNIQUE
        ].startswith(TIDE_SENSOR_FORECAST):
            self._attr_name = self._attr_name + " (verwacht)"

        if entry[CONST_PROCES_TYPE] == "astronomisch" and not entry[
            CONST_SENSOR_UNIQUE
        ].startswith(TIDE_SENSOR_CALCULATED):
            self._attr_name = self._attr_name + " (berekend)"

        # self._attr_name = self._attr_name + entry[CONST_GROUP_CODE]

        # Original
        self._id = entry[CONST_LOC_CODE]
        self._long = entry[CONST_LONG]
        self._lat = entry[CONST_LAT]
        self._unit = entry[CONST_UNIT]
        self._grootheid = entry[CONST_MEAS_CODE]
        self._property = entry[CONST_PROP]
        self._name = entry[CONST_LOC_NAME]
        self._comp_code = entry[CONST_COMP_CODE]
        self._attr_unique_id = entry[CONST_DEVICE_UNIQUE] + entry[CONST_SENSOR_UNIQUE]
        self._procestype = entry[CONST_PROCES_TYPE]
        self._sensor_unique = entry[CONST_SENSOR_UNIQUE]

        self._groepering = None
        if CONST_GROUP_CODE in entry:
            self._groepering = entry[CONST_GROUP_CODE]

        self._attr_state_class = SensorStateClass.MEASUREMENT

        if CONST_ENABLE in entry and entry[CONST_ENABLE] == 0:
            self._attr_entity_registry_enabled_default = False

        if entry[CONST_MEAS_CODE] == "T":
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_icon = "mdi:water-thermometer"
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
        elif entry[CONST_MEAS_CODE] == "WINDSHD":
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:windsock"
            self._attr_device_class = SensorDeviceClass.WIND_SPEED
        elif entry[CONST_MEAS_CODE] == "STROOMSHD":
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:speedometer"
            self._attr_device_class = SensorDeviceClass.SPEED
        elif entry[CONST_MEAS_CODE] == "LUCHTDK":
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:airballoon"
            self._attr_device_class = SensorDeviceClass.PRESSURE
        elif entry[CONST_MEAS_CODE] == "Fp":
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:sine-wave"
            self._attr_device_class = SensorDeviceClass.FREQUENCY
        elif entry[CONST_MEAS_CODE] in ("HTE3", "H1/3", "Hm0", "HEFHTE"):
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:signal-distance-variant"
            self._attr_device_class = SensorDeviceClass.DISTANCE
        elif (
            entry[CONST_SENSOR_UNIQUE] == TIDE_SENSOR_CALCULATED + "_LW"
            or entry[CONST_SENSOR_UNIQUE] == TIDE_SENSOR_FORECAST + "_LW"
        ):
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:wave-arrow-down"
            self._attr_device_class = SensorDeviceClass.DISTANCE
        elif (
            entry[CONST_SENSOR_UNIQUE] == TIDE_SENSOR_CALCULATED + "_HW"
            or entry[CONST_SENSOR_UNIQUE] == TIDE_SENSOR_FORECAST + "_HW"
        ):
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:wave-arrow-up"
            self._attr_device_class = SensorDeviceClass.DISTANCE
        elif entry[CONST_MEAS_CODE] == "WATHTE":
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:format-line-height"
            self._attr_device_class = SensorDeviceClass.DISTANCE
        else:
            self._attr_native_unit_of_measurement = entry[CONST_UNIT]
            self._attr_icon = "mdi:water-circle"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry[CONST_DEVICE_UNIQUE]}")},
            manufacturer=entry[CONST_LOC_CODE],
            name=entry[CONST_LOC_NAME],
            entry_type=DeviceEntryType.SERVICE,
        )

        self._last_data = 0
        self._last_check = 0
        self._expec_time = 0
        self._forecast = []
        self._attrs = {}
        self._failed_updates = 0

    @property
    def extra_state_attributes(self) -> None:
        """Add extra attributes with time of last data and time of last check."""

        # For measurements, put last data & last check in the attributes
        if self._procestype == "meting":
            self._attrs = {
                ATTR_LAST_DATA: self._last_data,
                ATTR_LAST_CHECK: self._last_check,
            }
        # If it's not a measurement, but it's water-height : put expected peak time & last check in the attributes
        elif self._sensor_unique.startswith(
            TIDE_SENSOR_CALCULATED
        ) or self._sensor_unique.startswith(TIDE_SENSOR_FORECAST):
            self._attrs = {
                ATTR_EXPECTED_TIME: self._expec_time,
                ATTR_LAST_CHECK: self._last_check,
            }
        # Else (so no measurement and no calculated or forecasted sensor) list with times and values
        else:
            self._attrs = {
                ATTR_FORECAST: self._forecast,
                ATTR_LAST_CHECK: self._last_check,
            }

        return self._attrs

    async def async_update(self) -> None:
        """Fetch new data from Waterinfo and update the state."""

        selected = {
            "Compartiment.Code": self._comp_code,
            "Grootheid.Code": self._grootheid,
            "Hoedanigheid.Code": self._property,
            "ProcesType": self._procestype,
            "Code": self._id,
            "Lat": self._lat,
            "Lon": self._long,
            "Coordinatenstelsel": self._coord,
            "Naam": self._name,
        }

        location = pd.Series(selected)

        if self._sensor_unique.startswith(TIDE_SENSOR_CALCULATED):
            if self._groepering:
                location["Groepering.Code"] = self._groepering
            job = (
                collectCalculatedTideObservation,
                location,
                self._sensor_unique.endswith("_LW"),
            )
        elif self._sensor_unique.startswith(TIDE_SENSOR_FORECAST):
            job = (
                collectForecastTideObservation,
                location,
                self._sensor_unique.endswith("_LW"),
            )
        elif self._procestype != "meting":
            job = (collectExpectation, location)
        else:
            job = (collectObservation, location)

        try:
            result = await self.hass.async_add_executor_job(*job)
        except (WaterinfoNoDataError, DdlpyNoDataError, OSError) as err:
            # Expected situations: Waterinfo has no (usable) data right now, or
            # the webservice is unreachable / returned an HTTP error.
            # (requests' exceptions and ddlpy's IOError are OSError subclasses.)
            self._handle_update_failure(err, unexpected=False)
            return
        except Exception as err:  # noqa: BLE001 - never let one sensor crash the update loop
            self._handle_update_failure(err, unexpected=True)
            return

        self._handle_update_success()
        self._last_check = dt.now(timezone.utc)

        if "forecast" in result:
            self._attr_native_value = result["last_value"]
            self._forecast = result["forecast"]
            return

        self._attr_native_value = result["observation"]
        if self._procestype == "meting":
            self._last_data = result["tijdstip"]
        else:
            self._expec_time = result["tijdstip"]

        _LOGGER.debug(
            "%s: observation %s at %s",
            self._describe(),
            result["observation"],
            result["tijdstip"],
        )

    def _describe(self) -> str:
        """Return a human readable description of this sensor for log messages."""
        return f"{self._name} - {self._attr_name}"

    def _handle_update_failure(self, err: Exception, unexpected: bool) -> None:
        """Log a failed update once per outage instead of on every poll.

        The sensor keeps its last known value; the Last_Check attribute shows
        when data was last retrieved successfully.
        """
        self._failed_updates += 1

        if self._failed_updates > 1:
            _LOGGER.debug(
                "%s: still no data (%d attempts): %s",
                self._describe(),
                self._failed_updates,
                err,
            )
            return

        if unexpected:
            # Something we did not anticipate: log the traceback so it can be
            # reported, but only once per outage.
            _LOGGER.error(
                "%s: unexpected error while processing Waterinfo data. "
                "Keeping the last known value and retrying every %s",
                self._describe(),
                SCAN_INTERVAL,
                exc_info=err,
            )
        else:
            _LOGGER.warning(
                "%s: no data from Waterinfo (%s). "
                "Keeping the last known value and retrying every %s",
                self._describe(),
                err,
                SCAN_INTERVAL,
            )

    def _handle_update_success(self) -> None:
        """Log recovery after one or more failed updates."""
        if self._failed_updates:
            _LOGGER.info(
                "%s: data from Waterinfo is available again (after %d failed attempts)",
                self._describe(),
                self._failed_updates,
            )
        self._failed_updates = 0


class WaterinfoNoDataError(Exception):
    """Waterinfo returned no usable data; an expected, usually temporary situation."""


def _numeric_values(observations: pd.DataFrame) -> pd.Series:
    """Return the numeric values of a ddlpy response as a clean time series.

    The result is indexed by UTC timestamps, sorted in time and contains no
    missing values. Raises WaterinfoNoDataError when nothing usable is left.
    """
    if observations is None or observations.empty:
        raise WaterinfoNoDataError("empty response")

    column = "Meetwaarde.Waarde_Numeriek"
    if column not in observations.columns:
        raise WaterinfoNoDataError(f"response has no '{column}' column")

    values = pd.to_numeric(observations[column], errors="coerce")
    if "Tijdstip" in observations.columns:
        timestamps = pd.to_datetime(observations["Tijdstip"], utc=True, errors="coerce")
    else:
        timestamps = pd.to_datetime(observations.index, utc=True, errors="coerce")

    series = pd.Series(values.to_numpy(), index=pd.DatetimeIndex(timestamps))
    series = series[series.notna() & series.index.notna()].sort_index()

    if series.empty:
        raise WaterinfoNoDataError("response contains no numeric values")

    return series


def collectObservation(data: pd.Series) -> dict:
    """Collect the newest recent measurement for a location/measurement."""
    latest = None
    try:
        values = _numeric_values(ddlpy.measurements_latest(data))
        latest = (values.iloc[-1], values.index[-1])
    except Exception as err:  # noqa: BLE001 - fall back to the bounded request below
        _LOGGER.debug("Unable to retrieve latest observations: %s", err)

    now = dt.now(timezone.utc)
    freshness_cutoff = pd.Timestamp(now - timedelta(days=DEFAULT_TIMEDELTA))

    # OphalenLaatsteWaarnemingen can omit the active series and return only
    # historical series. Fall back to a bounded observations request when
    # its newest result is missing or older than the integration's active
    # measurement window.
    if latest is None or latest[1] < freshness_cutoff:
        recent = ddlpy.measurements(
            data,
            start_date=now - timedelta(days=DEFAULT_TIMEDELTA),
            end_date=now,
        )
        try:
            values = _numeric_values(recent)
        except WaterinfoNoDataError:
            if latest is None:
                raise WaterinfoNoDataError(
                    f"no measurements in the last {DEFAULT_TIMEDELTA} days"
                ) from None
        else:
            if latest is None or values.index[-1] > latest[1]:
                latest = (values.iloc[-1], values.index[-1])

    return {
        "observation": float(latest[0]),
        "tijdstip": latest[1].to_pydatetime(),
    }


def collectCalculatedTideObservation(data: pd.Series, is_low_tide: bool) -> dict:
    """Collect the next calculated (astronomical) high or low tide."""
    # According to documentation we need to start from 10 minutes ago until at most 2 days in the future
    # One day should be enough to get the next low and high tide
    now = dt.now(timezone.utc)
    values = _numeric_values(
        ddlpy.measurements(
            data,
            start_date=now - timedelta(minutes=10),
            end_date=now + timedelta(days=1),
        )
    )

    # The first two extremes are the next high and the next low tide
    first_two = values.head(2)
    if len(first_two) < 2:
        raise WaterinfoNoDataError("fewer than two calculated tide extremes")

    pos = int(
        first_two.to_numpy().argmin() if is_low_tide else first_two.to_numpy().argmax()
    )

    return {
        "observation": float(first_two.iloc[pos]),
        "tijdstip": first_two.index[pos].to_pydatetime(),
    }


def collectForecastTideObservation(data: pd.Series, is_low_tide: bool) -> dict:
    """Collect the next forecasted high or low tide (derived from the forecasted water levels)."""
    # To make sure we can catch an ongoing tide we start 6 hours back and go 1 day forward
    now = dt.now(timezone.utc)
    series = _numeric_values(
        ddlpy.measurements(
            data,
            start_date=now - timedelta(hours=6),
            end_date=now + timedelta(days=1),
        )
    )
    values = series.to_numpy()

    # Savitzky-Golay filter parameters:
    # window_length: must be odd, ~1-2 hours of data points
    # polyorder: polynomial order (3 works well for tidal curves)
    window_length = min(13, len(values) if len(values) % 2 == 1 else len(values) - 1)
    if window_length < 5:
        raise WaterinfoNoDataError(
            f"only {len(values)} forecast values, too few to find tides"
        )

    smoothed: np.ndarray = savgol_filter(
        values, window_length=window_length, polyorder=3
    )

    peak_params = {
        "distance": 24,  # 4 hours minimum between extremes
        "prominence": 10,  # 10 cm minimum prominence
        "width": 3,  # peak must span at least 3 points
    }

    # Find troughs by inverting the signal
    indices, _ = find_peaks(-smoothed if is_low_tide else smoothed, **peak_params)

    # Only extremes from now on are of interest
    upcoming = [i for i in indices if series.index[i] >= now]
    if not upcoming:
        raise WaterinfoNoDataError(
            f"no upcoming {'low' if is_low_tide else 'high'} tide in the forecast"
        )

    idx = int(upcoming[0])
    return {
        "observation": float(series.iloc[idx]),
        "tijdstip": series.index[idx].to_pydatetime(),
    }


def collectExpectation(data: pd.Series) -> dict:
    """Collect expected values for given location/measurement."""
    start_date = dt.now(timezone.utc) - timedelta(hours=1)
    end_date = start_date + timedelta(days=1)

    series = _numeric_values(
        ddlpy.measurements(data, start_date=start_date, end_date=end_date)
    )

    forecast = [
        {ATTR_TIMES: timestamp, ATTR_VALUES: float(value)}
        for timestamp, value in series.items()
    ]

    _LOGGER.debug(
        "%s predicted elements for %s at %s",
        len(forecast),
        data["Grootheid.Code"],
        data["Naam"],
    )

    return {"forecast": forecast, "last_value": forecast[-1][ATTR_VALUES]}
