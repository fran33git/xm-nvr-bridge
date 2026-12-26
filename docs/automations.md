# Automation examples

These examples assume a camera device renamed to *Garden*. Entity names depend on yours: copy them
from **Settings → Devices & services → XM NVR Bridge**.

## A camera went offline

Wi-Fi cameras often drop out for a few seconds, so wait before sending an alert.

```yaml
- alias: Garden camera offline
  triggers:
    - trigger: state
      entity_id: binary_sensor.garden_connectivity
      to: "off"
      for: "00:10:00"
  actions:
    - action: notify.notify
      data:
        message: The garden camera has been offline for 10 minutes.
```

## Someone is in the garden at night

The person sensor ignores animals, cars and moving branches, as far as the camera can tell them apart.
It only exists on cameras that can recognise a person.

```yaml
- alias: Someone in the garden at night
  triggers:
    - trigger: state
      entity_id: binary_sensor.garden_person
      to: "on"
  conditions:
    - condition: sun
      after: sunset
      before: sunrise
      after_offset: "00:30:00"
  actions:
    - action: camera.snapshot
      target:
        entity_id: camera.garden
      data:
        filename: /media/garden.jpg
    - action: notify.notify
      data:
        message: There is someone in the garden.
```

## A camera stopped recording

A camera can show live video and still record nothing. This checks every morning that each one
recorded something in the past two days. `unknown` means nothing in the past week.

```yaml
- alias: Garden camera not recording
  triggers:
    - trigger: time
      at: "09:00:00"
  conditions:
    - condition: template
      value_template: >
        {% set last = states('sensor.garden_last_recording') | as_datetime(none) %}
        {{ last is none or now() - last > timedelta(days=2) }}
  actions:
    - action: notify.notify
      data:
        message: The garden camera has not recorded anything for two days.
```

## No recording while you are at home

On a recorder that records on motion, turning motion detection off also stops
the recordings.

```yaml
- alias: Indoor camera follows the alarm
  triggers:
    - trigger: state
      entity_id: alarm_control_panel.home
      to: ["armed_away", "disarmed"]
  actions:
    - action: "switch.turn_{{ 'on' if trigger.to_state.state == 'armed_away' else 'off' }}"
      target:
        entity_id: switch.hall_motion_detection
```

## White light at sunset

For cameras with a white light.

```yaml
- alias: Garden light until 23
  triggers:
    - trigger: sun
      event: sunset
      id: "on"
    - trigger: time
      at: "23:00:00"
      id: motion
  actions:
    - action: select.select_option
      target:
        entity_id: select.garden_white_light
      data:
        option: "{{ trigger.id }}"
```

Every change is written to the permanent memory of the camera. A few changes a day are fine; do not
drive these settings from something that changes every minute.
