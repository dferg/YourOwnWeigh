# YourOwnWeigh → Home Assistant

A Home Assistant integration that shows each person's latest measurements from your
YourOwnWeigh server. Every person becomes a device with a sensor for each metric
they have: weight, fat mass, body fat, fat-free mass, muscle mass, water mass, bone
mass, heart rate and the other named metrics of the
[Readings API](../../contracts/readings/v1/README.md).

It reads from the server; it never writes to it and never talks to a scale.

## How it stays up to date

- Home Assistant asks the server for recent readings every five minutes (adjustable).
  Anything that arrived while Home Assistant or the network was down is picked up at
  the next check, so no reading is lost.
- Optionally, YourOwnWeigh's [reading webhook](../../contracts/webhooks/v1/README.md)
  tells Home Assistant the moment a reading arrives, and the sensors update within
  seconds. The webhook only says "look now": the values still come from the
  password-protected API, so someone who learns the webhook address cannot plant a
  measurement.

If the server is unreachable, the sensors keep their last values.

## Requirements

- A recent Home Assistant (tested with 2026.11).
- Home Assistant must be able to reach the YourOwnWeigh server over HTTP(S). A server
  that uses a private or self-signed certificate works with certificate verification
  turned off.
- A Sync API password (YourOwnWeigh: **Settings → Sync API Password**). Use a separate
  one rather than the administrator password. The same password protects every
  person's readings.

## Install

1. Copy the [`custom_components/yourownweigh`](custom_components/yourownweigh) folder
   into the `custom_components` folder of your Home Assistant configuration
   (`/config/custom_components/yourownweigh`). Create `custom_components` if it does
   not exist.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration**, choose **YourOwnWeigh**,
   and enter the server address and the Sync API password.
4. The last screen shows a webhook address. To get updates within seconds, paste it
   into YourOwnWeigh under **Settings → Reading Webhook** and press **Send Test**.
   The address is shown again under the integration's **Configure**. For the webhook
   the server must be able to reach Home Assistant; skip this step if it cannot.

People and metrics that appear later (a new user, a first heart-rate reading) get
their devices and sensors automatically.

## Notes

- Mass sensors are reported in kilograms with the weight device class, so Home
  Assistant can display them in pounds or stones: change the unit in the sensor's
  settings.
- Each sensor carries `measured_at`, `scale` and `reading_id` attributes for the
  reading its value came from. A weight-only weigh-in leaves the body-composition
  sensors on their previous values.
- Readings that YourOwnWeigh could not attribute to a person appear once you assign
  them in YourOwnWeigh.
- Only the latest values become sensor states. Home Assistant's history starts when
  the integration is installed; older readings stay in YourOwnWeigh.

## Tests

The reading reduction is tested without Home Assistant:

```sh
python3 -m unittest discover -s "connectors/Home Assistant/tests"
```
