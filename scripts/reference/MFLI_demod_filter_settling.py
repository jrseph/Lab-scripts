"""
MFLI demodulator filter settling time reference table.

Values are given as multiples of the filter time constant (tau)
Access as df.loc[filter_order, "settling_percentage"]

From https://docs.zhinst.com/mfli_user_manual/signal_processing_basics.html
"""

import pandas as pd

# Define the reference table data
data = {
    "Filter Order": [1,     2,     3,     4,     5,     6,     7,     8],
    "50%":          [0.7,   1.7,   2.7,   3.7,   4.7,   5.7,   6.7,   7.7],
    "63%":          [1.0,   2.1,   3.3,   4.4,   5.5,   6.5,   7.6,   8.6],
    "90%":          [2.3,   3.9,   5.3,   6.7,   8.0,   9.3,   10.5,  11.8],
    "95%":          [3.0,   4.7,   6.3,   7.8,   9.2,   10.5,  11.8,  13.1],
    "99%":          [4.6,   6.6,   8.4,   10.0,  11.6,  13.1,  14.6,  16.0],
}

# Create the DataFrame and set Filter Order as the index for quick lookups
settling_df = pd.DataFrame(data).set_index("Filter Order")

if __name__ == "__main__":
    print(settling_df)

    print("\nExample usage:")
    filter_order = 4
    settling_percentage = "95%"
    settling_time_multiplier = settling_df.loc[filter_order, settling_percentage]
    print(f"Filter order: {filter_order}, Settling percentage: {settling_percentage}, "
          f"Settling time multiplier (in units of tau): {settling_time_multiplier}")
