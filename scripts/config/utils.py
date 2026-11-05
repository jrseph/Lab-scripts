from typing import Any, Type

def prompt_user(msg: str, default: Any, target_type: Type) -> Any:
    """Prompt for input with a default, loop until valid."""
    while True:
        user_in = input(f"{msg} (default: {default}): ").strip()
        if not user_in:
            user_in = str(default)
        try:
            if target_type == bool:
                if user_in.lower() in ("y", "yes", "true", "1"):
                    return True
                elif user_in.lower() in ("n", "no", "false", "0"):
                    return False
                else:
                    raise ValueError
            return target_type(user_in)
        except ValueError:
            print(f"--> Invalid input. Please enter a valid {target_type.__name__}.")


def prompt_select(msg: str, options: list[str], default: str) -> str:
    """Prompt for a choice from a fixed list."""
    options_str = "/".join(options)
    while True:
        user_in = input(f"{msg} [{options_str}] (default: {default}): ").strip()
        if not user_in:
            return default
        if user_in in options:
            return user_in
        print(f"--> Please choose one of: {options_str}")