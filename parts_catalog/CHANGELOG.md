# Changelog

## 1.0.66

- Purchased: record when you bought a vehicle (＋ Purchased by its Service history), with the mileage, price and seller.
  It's a line of its own in the service history and its CSV export.
- Miles per year can count all miles or only those since the purchase: tap the estimate next to the odometer and
  switch. Each vehicle remembers its choice.
- AI agents: set_purchase.

## 1.0.65

- Estimated due dates follow how much you've been driving lately (the last 3 months) instead of the past year's
  average, so services due by mileage show up in time when you drive more. With too few recent readings it still
  uses the past year.

## 1.0.64

- Using some of a part's quantity in a service: the installed ones keep the part's photos and tags, and give back
  anything added to them if the service is removed.
- Searching parts also looks at their tags, and the exported parts list has a Tags column.

## 1.0.63

- Miles per year: a ballpark of how far you drive each vehicle in a year, next to its odometer. Tap it for the
  readings behind it as a chart and a list (also under a vehicle's Details), where a wrong reading can be deleted.
  It uses the past year's readings, including those from logged services.
- The ＋ menu on Parts no longer shows an empty button.

## 1.0.62

- Parts filters are one quiet row instead of rows of pills: Vehicle, Status and Tags menus (Tags opens a checklist,
  with Edit tags in it), the count, and one ＋ for adding a part or a purchase or exporting the list. A menu turns
  dark only while it's filtering.

## 1.0.61

- Parts grid: each card's name area is coloured by status (Needed red, Check amber, Ordered blue, On hand green,
  Installed grey) with the status written on it, instead of a small label on the photo.

## 1.0.59

- Part photos: a picture of the same kind of part (not that exact one) is labelled "Similar part" on the part's
  page and never shown in front of your own photo or an exact one. AI agents: set_part_photo takes similar.

## 1.0.56

- Parts look like a parts shop: a grid of photos with the name and part number. Pick a vehicle, tap tags (Engine,
  Transmission, Suspension, Interior...) to narrow it down, filter by status, or search by name or number.
- Tap a part for its page: photos, part number (tap Copy), status, tags, when it was ordered and installed, where it's
  stored, receipt and notes. Mark installed asks for the date and mileage.
- Photos belong to the part: add your own, paste a picture's address (Google Images link included), pick the main
  one. Older "Part photo" files can be moved onto their parts.
- Tags: one shared list, added and renamed under Edit tags. Existing categories become tags on first start.
- AI agents: list_tags, tag_parts, edit_tag, set_part_photo, remove_part_photo and get_part; list_parts filters by
  tag and photo; add_parts and update_part take tags.

## 1.0.55

- Needed now: mark any service as needed (the Needed link on a vehicle's Upcoming services, or the checkbox when
  editing it). It counts as overdue on the card, in Home Assistant (status "Needed") and for AI agents, and goes to
  the top of the list until you log it.
- Job to do: a one-off job for a vehicle (＋ Job to do), such as fixing a leak. It shows as needed and leaves the
  list once logged; deleting that service brings it back.
- AI agents: add_schedule and update_schedule take needed.

## 1.0.54

- Projects: each step has its own notes. Tap a step to open them (torque specs, order of work, things to check), and
  add or edit them right there. Editing the project keeps every step's notes.

## 1.0.52

- Restore: a backup that fails partway changes nothing, a damaged catalog database is refused, and a restore brings
  the backup's card layout, quick services and catalog switch. Restores, photos, receipts and catalog imports of any
  size work through the sidebar.
- Home Assistant: sensor ids no longer change when a vehicle is renamed, reordered or hidden; sensors a vehicle no
  longer has are removed; the estimated due date is an attribute; the dashboard YAML pastes under `views:`; the
  add-on options have names and descriptions; Settings shows how Home Assistant can send an odometer reading.
- Services: a service whose estimated due date is within 30 days reads due soon; a dragged order stays inside each
  state; deleting a service returns its parts to On hand and removes its odometer reading; using part of a
  quantity can be undone.
- Odometer: a reading that doesn't fit the log isn't logged, a reading can be deleted, and the driving rate uses the
  first and last reading.
- Parts and files: filters stay in the address, the CSV exports what the list shows, parts set aside for a project
  say so, and files without a vehicle are listed under All parts > Not assigned.
- Phones: the Parts and Upcoming tables fit the screen, touch targets are finger-sized, number fields open a number pad.
- Dialogs and errors: messages raised in a dialog are seen, a late answer no longer closes the wrong thing, and
  failed requests say what went wrong.
- Catalog: better search (words with digits, diagram codes, spaced part numbers), CSV columns map by name, more page
  formats import, unreadable dates are reported, export from the app.
- AI agents: tools to correct or delete a service, change a schedule and move a part; log_service refuses an
  ambiguous schedule name.
- Add-on: stops at once, Home Assistant backups stop it while they run, images are built only after the tests pass,
  and a published version is never overwritten.
- Stricter input: values that aren't cleanly numbers or real dates are refused with a message naming the field.

## 1.0.50

- Garage cards keep the same layout on every vehicle: the reorder arrows stay in the top corner, long names wrap
  under them, due tags sit under the name, and the "New reading" box is a full-width row under the mileage.

## 1.0.48

- Quick services: Log a service shows only the jobs you tick (by default wash, fuel fill-up, oil top-up, tire
  pressure). Pick them, or add your own, under Settings > Quick services.
- Car wash weather (Settings): a notification when it's warm and no rain is forecast for the next 48 hours, using a
  Home Assistant weather entity. Also adds binary_sensor.garage_wash_weather.
- Files: a "Part photo" type, filter buttons by type, and upload behind a button. Phones show a shorter list.
- Vehicle notes at the top of each vehicle page (and an agent tool to set them).
- Safer restore: a failed restore changes nothing, and the safety copy is made first.
- Dates are checked when saved, so a badly written date can no longer break the garage page.
- A service logged without mileage keeps the last known mileage for mileage-based schedules.
- Dialogs show errors inside the dialog, Save can't be tapped twice, and default dates use your time zone.
- Overdue and due-soon services stay on top after reordering. "Finish & log" only marks a project done once the
  service is saved.
- The add-on stops cleanly and has a health check.

## Earlier

Projects, dismissable and reorderable upcoming services, quick jobs, part quantities, a new look, Home Assistant
sensors, an MCP endpoint for AI agents, chunked uploads for big manuals, and the optional parts catalog.
