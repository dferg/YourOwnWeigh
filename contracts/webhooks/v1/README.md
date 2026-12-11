# Reading Webhook

Set one URL under **Settings → Reading Webhook**. The server then sends an HTTP
`POST` with a JSON body for every newly stored measurement group, as soon as the
scale's upload has been committed. No polling and no Sync API password are needed
by the receiver.

```json
{
  "version": 1,
  "event": "reading.created",
  "user": { "id": 17, "name": "Alex", "short_name": "ALX" },
  "reading": {
    "id": 412,
    "scale": "Bathroom",
    "meastime": 1795000000,
    "timestamp": "2026-11-18T07:06:40.000Z",
    "time_quality": "trusted",
    "received_at": "2026-11-18T07:07:05.000Z",
    "ordering_time": 1795000000,
    "weight_kg": 80.25,
    "metrics": { "weight_kg": 80.25, "fat_mass_kg": 16.4 },
    "measures": [
      { "type": 1, "value": 80250, "unit": -3 },
      { "type": 8, "value": 16400, "unit": -3 }
    ],
    "group": { "meastime": 1795000000, "measures": [] },
    "value": 80250,
    "unit": -3,
    "attribution": "device",
    "candidate_ids": [17]
  }
}
```

`reading` is the same object the [Readings API](../../readings/v1/README.md)
returns, without `health_sync_acknowledged_at`. The same rules apply: a group may
have no weight (`weight_kg: null`), only received metrics appear in `metrics`, and
`timestamp` is `null` when the scale's clock was not trusted.

## Events

| `event` | Sent when | `user` |
| --- | --- | --- |
| `reading.created` | A scale uploads a group the server has not stored before | The recognised user, or `null` if unassigned or ambiguous |
| `reading.assigned` | An unassigned reading is assigned to a user on the Readings page | That user |
| `test` | **Send Test** is pressed in Settings | `null`, and `reading` is `null` |

Receivers should ignore events they do not know and tolerate new fields. `version`
changes only for incompatible changes.

## Delivery

- One request per group. Groups from one upload are sent oldest first, so a
  receiver that keeps only the latest value ends on the newest reading when a
  scale uploads a backlog.
- A retried upload from the scale is stored once and announced once.
- Delivery is attempted once, with a ten-second timeout. Any `2xx` status counts
  as delivered; redirects are not followed. There is no retry queue: the scale's
  upload is acknowledged regardless, and the reading stays available through the
  Readings API. If one group fails, the remaining groups of that upload are not
  sent.
- Settings shows the time and outcome of the most recent attempt.
- The request carries `Content-Type: application/json` and
  `User-Agent: YourOwnWeigh-Webhook/1`. There is no signature; treat the URL as
  the credential, as Home Assistant webhooks do.

The URL may be plain `http://` on a private network. It is stored in the settings
table, is not included in database exports, and is never written to logs or the
delivery status. On Cloudflare the Worker can only reach publicly routable
receivers.
