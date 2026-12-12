# Delivering reminders without the dashboard (macOS launchd)

`trine remind run` delivers every reminder that is due, once, and exits. The example below runs
it every 60 seconds. trine does not install it; copy it yourself if you want it.

Save as `~/Library/LaunchAgents/dev.trine.remind.plist` (adjust the path to your `trine`,
see `which trine`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>dev.trine.remind</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/YOU/.venv/bin/trine</string>
    <string>remind</string>
    <string>run</string>
    <string>--quiet</string>
  </array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardErrorPath</key><string>/tmp/trine-remind.err</string>
</dict>
</plist>
```

Load it with `launchctl load ~/Library/LaunchAgents/dev.trine.remind.plist` and unload with
`launchctl unload ...`. On Linux use a cron line: `* * * * * /path/to/trine remind run --quiet`.
Notifications use `osascript` (macOS) or `notify-send` (Linux). Reminders marked "due" stay in
the dashboard until you mark them done or snooze them.
