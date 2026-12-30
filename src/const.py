"""Useful runtime constants that can be used throughout the program."""
import pathlib


FOLDER = pathlib.Path(__file__).parent.parent
DATA_FOLDER = FOLDER / "data"
CONFIG_FILE = DATA_FOLDER / "config.json"
LOG_FILE = DATA_FOLDER / "log.log"
CREDENTIALS_FILE = DATA_FOLDER / "_credentials.json"
SEEN_ACTIVITIES_FILE = DATA_FOLDER / "_seen_activities.txt"
COUNTERS_FILE = DATA_FOLDER / "counters.json"

BIN_FOLDER = FOLDER / "bin"
GEO_DLL_FILE = BIN_FOLDER / "geo.dll"
GEO_SO_FILE = BIN_FOLDER / "geo.so"
