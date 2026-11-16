import logging
from config.user_config import UserConfig

def apply_mips_config(station, config: UserConfig) -> None:
    """
    Safely pushes configuration settings from the Pydantic model
    to the MiPS hardware using the QCoDeS Mercury iPS driver.

    NOTE for future users: the QCoDeS iPS driver in this environment has been edited by hand to accept
    a serial (USB) connection and a magnet with only a Z axis. Updating qcodes removes those edits.
    See the comment above the `mips` entry in config/station_config.yaml for what was changed and why.
    The iPS is expected to move under Proteox (oi.DECS) control eventually, replacing this driver.
    """
    # Make sure the MiPS is actually connected
    if "mips" not in station.components:
        logging.warning("MiPS is not initialized in the current station. Skipping configuration.")
        return
    
    assert config.mips is not None, "MiPS configuration is required in the UserConfig for this measurement."

    # Name instrument components for easier access
    mips = station.mips
    grpz = mips.GRPZ

    # Apply configuration settings from the UserConfig model to the MiPS instrument
    logging.info(f"Applying MiPS configuration settings")
    
    # Set GRPZ ramp rate
    grpz.field_ramp_rate(config.mips.ramp_rate / 60)  # User config takes T/min since that is what is also on the physical instrument, but the driver uses T/s, so we need to convert here
    new_ramp_rate = grpz.field_ramp_rate()
    logging.debug(f"New MiPS ramp rate: {new_ramp_rate*60:.3f} T/min")

    # Later on, when magnet <--> fridge communication is fixed, we can add parameters such as pt1_temp etc
    
    # Set maximum field limits (if applicable)
    # # # # max_field: Callable = lambda x, y, z: np.isclose(x, 0) and np.isclose(y, 0) and (-8.0 <= z <= +8.0)  # T
    x_lim = config.mips.max_field_x
    y_lim = config.mips.max_field_y
    z_lim = config.mips.max_field_z
    mips.set_new_field_limits(
        lambda x, y, z: (-1*x_lim <= x <= x_lim) and (-1*y_lim <= y <= y_lim) and (-1*z_lim <= z <= z_lim)
    )

    logging.info("MiPS configuration applied successfully.")