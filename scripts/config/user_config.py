import os
from typing import Optional
import yaml
from pydantic import BaseModel, ValidationError

# Import sub-modules
from config.utils import prompt_user
from config.mfli_config import MFLIConfig, build_mfli_config
from config.mips_config import MiPSConfig, build_mips_config

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_FILE = os.path.join(_SCRIPT_DIR, "last_config.yaml")

class UserConfig(BaseModel):
    mfli: Optional[MFLIConfig] = None
    mips: Optional[MiPSConfig] = None


def load_config(path: str = DEFAULT_CONFIG_FILE) -> UserConfig:
    """Load last config, falling back to hardcoded defaults if missing/corrupted."""
    if not os.path.exists(path):
        return UserConfig()

    with open(path, "r") as f:
        try:
            data = yaml.safe_load(f) or {}
            return UserConfig(**data)
        except (yaml.YAMLError, ValidationError, TypeError) as e:
            print(f"\n[WARNING] Error parsing config ({e}). Falling back to defaults.")
            return UserConfig()


def save_config(config: UserConfig, path: str = DEFAULT_CONFIG_FILE) -> None:
    """Save UserConfig to YAML."""
    try:
        data = config.model_dump(exclude_none=False)
        with open(path, "w") as f:
            yaml.safe_dump(data, f, default_flow_style=False)
        print(f"\n[INFO] Configuration saved to: {path}")
    except Exception as e:
        print(f"\n[ERROR] Could not save config: {e}")


# Registry maps instrument name -> (build function, schema class)
INSTRUMENT_REGISTRY = {
    "mfli":   (build_mfli_config,   MFLIConfig),
    "mips": (build_mips_config, MiPSConfig),
}


def build_config(config_path: str = DEFAULT_CONFIG_FILE,
                 required_instruments = ["mfli", "mips"]) -> UserConfig:
    last_session = load_config(config_path)

    print("\nRequired instruments for this session: " + ", ".join(required_instruments))
    print("Hit Enter to skip an instrument (carries forward last config).\n")

    updated = {}

    for name, (build_fn, _) in INSTRUMENT_REGISTRY.items():
        # Only prompt for instruments required for this session
        if name not in [instr.lower() for instr in required_instruments]:
            updated[name] = getattr(last_session, name, None)
            continue

        last_instrument_config = getattr(last_session, name, None)
        status = "configured" if last_instrument_config else "no previous config"
        reconfigure = prompt_user(
            f"Reconfigure {name}? [{status}] (y/n)", "n", bool
        )
        if reconfigure:
            updated[name] = build_fn(last_instrument_config)
        else:
            updated[name] = last_instrument_config

    new_session = UserConfig(**updated)
    save_config(new_session, config_path)
    return new_session


if __name__ == "__main__":
    # Test execution matching your layout
    config = build_config(required_instruments=["mfli"])
    print("\n[INFO] Final configuration:")
    print(config.model_dump_json(indent=4))