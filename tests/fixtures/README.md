# Recorded-reply fixtures

These JSON files are real replies from the paid Open-Meteo hosts, recorded on 2026-12-07
(Standard plan). Each file is the reply body as the provider sent it. The API key was
never part of a reply, so nothing was removed from the bodies.

| File | Host | Request |
|---|---|---|
| `forecast_one_pad.json` | `customer-api.open-meteo.com` | `/v1/forecast`, Cape Canaveral SLC-40, `hourly`, 2026-12-08 |
| `forecast_two_pads.json` | `customer-api.open-meteo.com` | `/v1/forecast`, SLC-40 and Kourou ELA-3 in one call |
| `current_two_pads.json` | `customer-api.open-meteo.com` | `/v1/forecast` with `current`, the same two pads |
| `archive_ifs.json` | `customer-archive-api.open-meteo.com` | `/v1/archive`, SLC-40, 2024-03-10, `models=ecmwf_ifs` |
| `archive_era5_land.json` | `customer-archive-api.open-meteo.com` | `/v1/archive`, SLC-40, 2010-06-01, `models=era5_land` |
| `error_bad_variable.json` | `customer-api.open-meteo.com` | HTTP 400, unknown `hourly` name |
| `error_out_of_range.json` | `customer-api.open-meteo.com` | HTTP 400, `start_date` beyond the forecast horizon |

Requests were built with the module's own provider code (same URL and query as a real
tick). The `apikey` query value is not in any file.

What the replies showed:

- The `current` block takes the same variable names as `hourly`, including
  `precipitation_probability`.
- `era5_land` and `ecmwf_ifs` are accepted `models` values on the paid archive host.
- For ERA5-Land at a coastal pad, only `temperature_2m` has values. Wind speed, wind
  direction, wind gusts, cloud cover and weather code are all null.

To record again, call the paid hosts only. Never the free hosts.
