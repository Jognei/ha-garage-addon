# Parts Catalog (Garage)

A garage tracker for your vehicles that runs inside Home Assistant: service history, upcoming maintenance,
parts to get / on hand / installed, manuals and receipts, plus an offline parts catalog with clickable diagrams.
Open **Garage** in the sidebar, or the same panel in the Home Assistant app. It works anywhere Home Assistant
works, and Home Assistant handles sign-in.

## Getting started
1. Open **Garage** in the sidebar and add your vehicles (**＋ Add a vehicle**).
2. Set up service schedules with the presets (oil, filters, plugs, fluids…) and enter when each was last done.
3. Log services as you do them. The odometer and the next due dates update, and parts you used get marked installed.

## Handy features
- **Order:** drag a vehicle card by its ⠿ handle, or use ↑ ↓. Home Assistant's sensors and the dashboard YAML
  follow the same order.
- **Hide a vehicle** you sold or put away (vehicle › Details › Hide vehicle). Its history is kept, and it drops off
  the garage page and out of the Home Assistant sensors. Bring it back from **Hidden vehicles** at the bottom of the garage.
- **Photo** per vehicle (vehicle › Details › Photo). It shows on the garage card, and big phone photos are shrunk.
- **Estimated due dates:** when a service is due by mileage, the app estimates when you'll get there from your
  driving over the last 3 months ("≈ Mar 2027"), or the past year if there are too few recent readings. A service whose estimate is within 30 days shows as due soon.
- **✓ on a garage card** logs that service as done, with the schedule already ticked.
- **Dismiss for now:** ✕ on a garage card (or **Dismiss** in vehicle › Services) stops an overdue or due-soon service
  showing as one until a date you pick. Logging it as done clears that, and **Bring back** undoes it. Until that
  date it also stays out of `sensor.garage_overdue` and `sensor.garage_due_soon`.
- **Service order:** drag a service by its icon, on the garage card or in vehicle › Services, to put it where you
  want. Overdue and due-soon services still come first. **Back to most urgent first** undoes it.
- **Quick services:** one-tap jobs (wash, fuel fill-up…) in **Log a service** that fill in what was done. Pick
  which ones show, and add your own, under **Settings › Quick services**.
- **Part quantities:** when you log a service, a part you have several of asks how many you used ("use 1 of 4").
  The ones you used are marked installed, and the rest stay as they were.
- **Customize cards** (garage page): show or hide the photo, the large odometer, the next project and the
  buttons, hide services that are OK, and pick how many upcoming services a card lists. It applies on every device.
- **Vehicle notes:** history, quirks and mods, at the top of the vehicle page (**＋ Add notes about this vehicle**).
- **Export CSV:** service history (vehicle › Services) and parts (Parts › ⬇ CSV), for a spreadsheet or a buyer.

## Projects
A project is a bigger job, like a brake overhaul or a suspension refresh, with steps to tick off and the parts you
set aside for it (vehicle › Projects). **Start** marks it in progress. **✓ Finish & log** opens **Log a service**
with the project's name, the steps you ticked in the notes, and its parts on hand ticked; the project is done when
you save that service. A vehicle's first open project shows on its garage card.

## Home Assistant sensors
The add-on keeps these up to date (turn off with **Publish sensors**):
- `sensor.garage_overdue`, `sensor.garage_due_soon`, `sensor.garage_parts_to_get`: totals
- per vehicle, `sensor.garage_<vehicle>_odometer`, `_status`, `_next_service`, `_next_service_due`, `_parts_to_get`,
  where `<vehicle>` is the vehicle's name in lower case with `_` for spaces when its sensors are first made. The ids
  stay when you rename, reorder, or hide and show a vehicle; to change them, edit **Sensor id** under vehicle › Details.

Use them in automations, e.g. a notification when `sensor.garage_overdue` goes above 0.

## A Garage dashboard tab
In the add-on, go to **Settings › Home Assistant dashboard** and copy the YAML it shows for your vehicles. Then in
your dashboard choose **Edit dashboard › ⋮ › Raw configuration editor**, and paste it under `views:`.

## Update the odometer from Home Assistant
If a sensor in Home Assistant knows a vehicle's odometer (from the car's own integration, for example), Home
Assistant can send it to the garage whenever it changes. The sensor must report miles, the unit the garage uses.
In the add-on, **Settings › Update the odometer from Home Assistant** shows the YAML below filled in with the
add-on's hostname and your vehicle ids. The hostname is `<repository id>-parts-catalog`, or
`local-parts-catalog` for a local install.

Add this to `configuration.yaml` and restart Home Assistant:
```yaml
rest_command:
  garage_odometer:
    url: "http://<add-on hostname>:8765/api/cars/{{ car_id }}/mileage"
    method: post
    content_type: "application/json"
    payload: '{"mileage": {{ mileage }}, "source": "home assistant"}'
```
Then an automation for each vehicle, with your sensor and the vehicle's id:
```yaml
alias: Garage odometer
triggers:
  - trigger: state
    entity_id: sensor.YOUR_ODOMETER
    to: null
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.state | is_number }}"
actions:
  - action: rest_command.garage_odometer
    data:
      car_id: <vehicle id>
      mileage: "{{ trigger.to_state.state | int }}"
```

## Car wash weather
Under **Settings › Car wash weather**, turn on **Tell me when it's a good day to wash the car** and pick a Home
Assistant weather entity. The add-on checks it every half hour. When it's warmer than your minimum and no rain is
forecast for as many hours ahead as you choose, it sends a notification to the phones you tick (with none ticked,
to Home Assistant's notifications). It sends no more often than you allow, not before the hour you set, and not
soon after you log a service with "wash" or "detail" in its name. **Send a test** tries it out.

While it's on, `binary_sensor.garage_wash_weather` is `on` on a good wash day, with a `summary` and the `reasons`
as attributes.

## AI agents (MCP)
Let an AI assistant such as Claude, or any app that supports MCP, work with your garage. It can list vehicles,
check what's due, read service history, record odometer readings, log services and correct or delete them, add or
change service schedules, write a vehicle's notes (`set_vehicle_notes`), and add, update or move parts.
1. In the add-on, go to **Settings › AI agents** and click **Turn on: create an agent key**.
2. Turn on **Direct network access** and set a host port under **Network**, so the agent can reach the add-on.
3. In the agent app, add an MCP server of type **HTTP**: `http://<home-assistant-ip>:<port>/mcp`, with the header
   `Authorization: Bearer <agent key>`.

Anyone with the key can change your garage data. **New key** locks out the old one, and **Turn off agent access**
disables it.

## Parts catalog
Turn it on under **Settings › Features** (it's off by default, because it starts empty). The **Catalog** tab is an offline parts catalog. Import your own data (JSON, CSV, saved HTML pages, diagram
images) under **Catalog › Data & import**. The catalog ships with BMW main group numbers and optional sample data
(marked SAMPLE). It doesn't download anything from the internet.

## Backups
Home Assistant backups include the add-on's data. The add-on stops briefly while Home Assistant backs it up, so the
copy is always consistent; until it starts again the Garage panel won't open and the sensors don't update.
You can also download everything as one zip under
**Settings › Download backup**, and restore it under **Settings › Restore from a backup**. That's also how you move
data between installs.

## Options
- **Direct network access** (`direct_access`, off): only Home Assistant can reach the add-on. Turn it on, and set a
  host port under **Network**, to reach it directly at `http://<home-assistant-ip>:<port>`. There's no password on
  that port, so only use it on a trusted network.
- **Publish sensors** (`publish_sensors`, on): create the Home Assistant sensors above. When it's off, the add-on
  removes them at its next start.
