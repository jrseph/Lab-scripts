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


# Registry maps instrument name -> (build function, schema class)
INSTRUMENT_REGISTRY = {
    "mfli":   (build_mfli_config,   MFLIConfig),
    "mips": (build_mips_config, MiPSConfig),
}


def load_config(path: str = DEFAULT_CONFIG_FILE) -> UserConfig:
    """
    Load the last saved config. Each instrument's section is loaded on its own, so one unusable
    section (e.g. an old-format preset) only affects that instrument: you'll be asked to configure
    it again, and the other instruments keep their saved settings.
    """
    if not os.path.exists(path):
        return UserConfig()

    try:
        with open(path, "r") as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        print(f"\n[WARNING] Could not read {path} ({e}). No saved settings will be used.")
        return UserConfig()
    if not isinstance(data, dict):
        print(f"\n[WARNING] {path} does not contain instrument settings. No saved settings will be used.")
        return UserConfig()

    sections = {}
    for name, (_, schema) in INSTRUMENT_REGISTRY.items():
        raw = data.get(name)
        if raw is None:
            continue
        try:
            sections[name] = schema(**raw)
        except (ValidationError, TypeError) as e:
            if isinstance(e, ValidationError):
                err = e.errors()[0]
                reason = f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            else:
                reason = str(e)
            print(f"\n[WARNING] The saved {name} settings could not be used ({reason}). "
                  f"You will be asked to configure {name} again.")
    return UserConfig(**sections)


def save_config(config: UserConfig, path: str = DEFAULT_CONFIG_FILE) -> None:
    """Save UserConfig to YAML."""
    try:
        data = config.model_dump(exclude_none=False)
        with open(path, "w") as f:
            yaml.safe_dump(data, f, default_flow_style=False)
        print(f"\n[INFO] Configuration saved to: {path}")
    except Exception as e:
        print(f"\n[ERROR] Could not save config: {e}")


def build_config(config_path: str = DEFAULT_CONFIG_FILE,
                 required_instruments = ["mfli", "mips"],
                 wiring=None) -> UserConfig:
    """`wiring` (from main.py) lets the MFLI prompts check and show values that depend on the dividers."""
    last_session = load_config(config_path)
    # Extra context passed to each instrument's builder
    context = {"mfli": {"wiring": wiring}}

    print("\nRequired instruments for this session: " + ", ".join(required_instruments))
    print("Hit Enter to skip an instrument (carries forward last config).\n")

    updated = {}

    for name, (build_fn, _) in INSTRUMENT_REGISTRY.items():
        # Only prompt for instruments required for this session
        if name not in [instr.lower() for instr in required_instruments]:
            updated[name] = getattr(last_session, name, None)
            continue

        last_instrument_config = getattr(last_session, name, None)
        if last_instrument_config is None:
            # Nothing to carry forward, so skipping isn't an option (it used to crash later in the run)
            print(f"No usable saved settings for {name}: please configure it now "
                  f"(press Enter at each prompt to accept the suggested default).")
            updated[name] = build_fn(None, **context.get(name, {}))
            continue

        reconfigure = prompt_user(
            f"Reconfigure {name}? [configured] (y/n)", "n", bool
        )
        if reconfigure:
            updated[name] = build_fn(last_instrument_config, **context.get(name, {}))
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