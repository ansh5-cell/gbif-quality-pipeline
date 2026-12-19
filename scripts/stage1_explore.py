"""Stage 1: pull ONE species from GBIF into a DataFrame and show what's messy.

Run from the project folder:
    python scripts/stage1_explore.py
    python scripts/stage1_explore.py "Ailuropoda melanoleuca"
"""

import sys
from pathlib import Path

# Let this script import our package from src/ without installing it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import gbif_client, profile  # noqa: E402
from gbif_quality.config import load_watchlist  # noqa: E402


def main():
    config = load_watchlist()
    start_year = config["settings"]["start_year"]

    # Default to the first species in the watchlist, unless a name was given.
    if len(sys.argv) > 1:
        scientific_name = sys.argv[1]
    else:
        scientific_name = config["species"][0]["scientific_name"]

    print(f"1) Looking up '{scientific_name}' in GBIF's species list...")
    match = gbif_client.resolve_species_key(scientific_name)
    print(f"   GBIF says: status={match['name_status']}, "
          f"accepted name='{match['gbif_accepted_name']}', key={match['species_key']}")

    print(f"\n2) Downloading records from {start_year} onward...")
    records, total_count = gbif_client.fetch_occurrences(match["species_key"], start_year)
    df = profile.records_to_dataframe(records)
    print(f"   DataFrame shape: {df.shape[0]} rows x {df.shape[1]} columns "
          f"(GBIF reported {total_count} matching records)")

    print("\n3) Key fields: % missing and the Python types found")
    print(profile.profile_fields(df).to_string(index=False))

    print("\n4) eventDate formats (one column, many formats):")
    for label, count in profile.count_event_date_formats(df).items():
        print(f"   {label:20s} {count}")

    print("\n5) basisOfRecord (how the record was made):")
    for label, count in profile.count_values(df, "basisOfRecord").items():
        print(f"   {label:20s} {count}")

    print("\n6) Countries (top 10):")
    for label, count in list(profile.count_values(df, "countryCode").items())[:10]:
        print(f"   {label:20s} {count}")

    print("\n7) Names on the records (same animal, different labels?):")
    for label, count in profile.count_values(df, "scientificName").items():
        print(f"   {label:45s} {count}")

    print("\n8) GBIF's own issue flags:")
    for label, count in profile.count_issue_flags(df).items():
        print(f"   {label:45s} {count}")

    print(f"\n9) Column count varies by record: the DataFrame has {df.shape[1]} columns,")
    print("   because different publishers send different fields.")


if __name__ == "__main__":
    main()
