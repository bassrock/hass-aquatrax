# AquaTrax for Home Assistant

Imports hourly water usage from the [AquaTrax](https://myaquatrax.com) utility customer
portal into Home Assistant as long-term statistics, so your utility's own AMI meter data
shows up in the Energy dashboard.

There is no public AquaTrax API. This integration logs in to the customer portal the same
way the website does.

## Supported Utilities

| Utility | Portal |
|---|---|
| City of Gilroy, CA | `myaquatrax.com/gilroy` |
| City of Morgan Hill, CA | `www.myaquatrax.com/morganhill` |

For Morgan Hill, choose `morganhill` and use your portal email and password.
If several accounts appear, match the full account number to the one in the portal.
The initial import requests up to 32 calendar dates at a time.

## Install

1. HACS → Integrations → ⋮ → Custom repositories → add this repo as an *Integration*.
2. Install **AquaTrax** and restart Home Assistant.
3. Settings → Devices & Services → Add Integration → **AquaTrax**, then sign in with your
   portal email and password. If the account has several meters, only ones that return
   hourly data are offered.

## What You Get

- **External statistic** `aquatrax:<utility>_<meter>_water` in gallons, hourly, with up to
  three years of available history. Add it in Settings → Dashboards → Energy → Water.
- **Latest data** sensor: the end of the newest hour the utility has published. AMI data
  usually lags by half a day or more.
- **Last full day usage** sensor: gallons for the most recent complete day.

## How It Works

- Each hourly poll checks the last three days for corrections. If the portal omits a
  reading, the integration retains any stored reading for that hour. Otherwise the
  hour stays missing. An explicit zero counts as a reading.
- The last full day sensor requires every hour of a local day, including both repeated
  hours when daylight saving time ends. Previously imported zeros cannot be
  distinguished from measured zeros without a fresh reading.
- Gilroy labels the end of each hour. Morgan Hill uses the displayed hour on its
  local date so midnight stays with the corresponding daily total.
- If the session expires the integration logs in again. If the password stops working,
  Home Assistant asks you to re-authenticate.

## Development

```
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/python -m pytest
```
