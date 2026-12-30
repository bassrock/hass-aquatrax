# AquaTrax for Home Assistant

Imports hourly water usage from the [AquaTrax](https://myaquatrax.com) utility customer
portal into Home Assistant as long-term statistics, so your utility's own AMI meter data
shows up in the Energy dashboard.

There is no public AquaTrax API. This integration logs in to the customer portal the same
way the website does.

## Supported utilities

| Utility | Portal |
|---|---|
| City of Gilroy, CA | `myaquatrax.com/gilroy` |
| City of Morgan Hill, CA | `www.myaquatrax.com/morganhill` |

Other cities on the same portal should work once their `utilityId` and portal slug are added
to `UTILITIES` in `const.py`. Pull requests welcome.

## Install

1. HACS → Integrations → ⋮ → Custom repositories → add this repo as an *Integration*.
2. Install **AquaTrax** and restart Home Assistant.
3. Settings → Devices & Services → Add Integration → **AquaTrax**, then sign in with your
   portal email and password. If the account has several meters, only ones that return
   hourly data are offered.

## What you get

- **External statistic** `aquatrax:<utility>_<meter>_water` in gallons, hourly, with the full
  history the portal has. Add it in Settings → Dashboards → Energy → Water.
- **Latest data** sensor: the end of the newest hour the utility has published. AMI data
  usually lags by half a day or more.
- **Last full day usage** sensor: gallons for the most recent complete day.

## How it works

- Polls every hour. Each poll rewrites the last 3 days of statistics because utilities often
  revise recent hours, and continues the running sum from the last stored hour, so there are
  no gaps or double counts.
- Gilroy labels each hour by its **end** in utility-local time (the "1:00 AM" reading
  covers 00:00 to 01:00). Morgan Hill uses the displayed local hour as the start.
- If the session expires the integration logs in again. If the password stops working,
  Home Assistant asks you to re-authenticate.

## Development

```
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/python -m pytest
```
