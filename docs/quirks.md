# Quirks and bugs of the stock app

Seen on app version 61.

## The crossed-out cloud stays on while connected

The icon is only redrawn with the clock face. It appears when the connection drops, but nothing removes it when the connection comes back. Any alarm action or settings action redraws it: send `100` or `79001` after each `REGISTER:`.

The crossed-out Wi-Fi is different: the clock got no answer when it pinged `holi.io`.

The small icon at the bottom is a crossed-out **bell**: no alarm is set.

## Alarms

**The sound starts low.** Whatever the volume, a built-in sound starts at the minimum and climbs step by step. The clock restores the volume when the alarm is stopped ✅.

**Snooze needs an answer.** While connected, a short press only sends `SNOOZE`, and the clock keeps ringing until it gets action `120`. Offline, it snoozes for 5 minutes by itself.

**A sync can erase a snooze.** Action `100` replaces everything, including a snooze made while the server was away. After a reconnection, wait 10 minutes after the last ring before you send it.

**Radio alarms can go wrong when the radio does not answer.** Depending on the timing, I have seen:

- several default sounds playing over each other, and only one of them stops with the button. Restart the clock to stop the rest.
- no sound at all, when the connection is refused at once.
- silence when the stream breaks: the player ignores the error.

The best protection is a radio address that always answers. The server in this repository relays the streams, and plays beeps when the radio is down. **If the server itself is down, a radio alarm is not safe: use a built-in sound for the mornings that matter.**

**Snoozing while a radio is still loading** (3 to 4 s) does not stop it: the radio starts after the snooze. The server here cuts the stream.

## The radio right after a start

When the app has just restarted, a radio may not play: its player is not ready yet, and the app only writes an error in its log. I saw it after killing the app, and once in the first minutes after a restart of the clock. A few minutes later, it worked.

## The clock can wake itself up

The wake word is sometimes detected in the clock's own voice. Seen once ✅, during the morning routine: the microphone opened, and the routine stopped there. The clock sends `TRIGGER_WORD_DETECT`, then `TRIGGER_WORD_TIMEOUT` when nobody speaks. The server here then moves on to the radio.

## The wake word is often missed during a radio

The app keeps listening, but it probably hears mostly its own speaker. The button always works.

## The wake word can disappear

If the app fails to open the voice print, it deletes it, and only the button works after that. It happened to me once, when the server asked for a new listening while the clock was reloading its wake word. Send action `79010` to record the voice again.

## Resets

What erases the settings:

- holding the three buttons
- the actions listed in ["Do not send these"](actions.md#do-not-send-these)
- having no token, after an `unauthorized` event for example

A missing server alone does not: I restarted a clock with its server off, and it kept its settings.

## Safe mode

After a power cut, the clock sometimes starts in Android's safe mode, with a label at the bottom left. It works almost normally in that mode, but settings made there may be lost. I found no reliable rule: it was frequent after a 30 s cut and rarer after longer ones. Unplug it for a few minutes and try again.
