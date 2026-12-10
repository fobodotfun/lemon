# Keeping a Mac mini always on

Lemon reaches your Mac whenever the Mac is awake and on the network. It does
not keep the Mac awake for you: macOS already has everything for that. This
page is the handful of settings, and the commands to set them yourself.

`lemon doctor` reads these settings and tells you, on its "Stays reachable"
line, if the Mac would sleep or stay off after a power cut. It never changes
them on its own. The installer asks once on a desktop Mac (or pass
`./install.sh --keep-awake`), and then runs exactly the command below.

## Never sleep, and come back after a power cut

```bash
sudo pmset -a autorestart 1 womp 1 sleep 0
```

- `autorestart 1`: start up again by itself when the power returns.
- `womp 1`: wake for network access.
- `sleep 0`: never sleep (the display may still switch off).

See what is set now with `pmset -g`. To undo it:

```bash
sudo pmset -a autorestart 0 sleep 1      # or: sudo pmset restoredefaults
```

The same switches are in System Settings > Energy: "Prevent automatic sleeping
when the display is off", "Wake for network access" and "Start up
automatically after a power failure".

On a MacBook, sleeping is normal and usually what you want. `sleep 0` only
applies while the lid is open; closed, a MacBook sleeps unless it is on power
with an external display.

## Awake just for a while

`caffeinate` ships with macOS and keeps the Mac awake without changing any
setting:

```bash
caffeinate -s                 # until you press Ctrl-C (on power)
caffeinate -s -t 28800        # for 8 hours
caffeinate -s npm run build   # for as long as that command runs
```

## FileVault, or coming back by itself: pick one

After a restart, Lemon and your sessions start when your user logs in.

- **FileVault on** (the default on new Macs): after a power cut the Mac
  restarts and waits at the unlock screen. Nothing of yours runs until someone
  types the password at the Mac. Your disk stays encrypted.
- **FileVault off, automatic login on** (System Settings > Users & Groups >
  "Automatically log in as"): the Mac comes all the way back by itself, and
  Lemon reopens your sessions. The disk is readable by anyone who takes the
  Mac.

Lemon never changes FileVault. Check which you have with `fdesetup status`.
A planned restart with FileVault on can skip the unlock screen once:
`sudo fdesetup authrestart`.

## The network after a restart

- **Wi-Fi** rejoins known networks by itself once the Mac is up. A cable is
  steadier for a Mac that is left alone.
- **Tailscale**: in the Tailscale menu, switch on "Launch at login" (the Mac
  App Store and standalone apps), so it connects as soon as you are logged in.
  With the open source `tailscaled` (`brew install tailscale`, then
  `sudo brew services start tailscale`) it runs as a system service and is up
  before anyone logs in. Also disable key expiry for the Mac in the Tailscale
  admin console (Machines > the Mac > Disable key expiry), or it drops off
  your tailnet after some months.
- **Other VPNs** (NordVPN Meshnet, ZeroTier, WireGuard): switch on their own
  "start at login" option.

## What Lemon does itself

Only this: when you log in after a restart, it waits for the network and
reopens the sessions that were running (`lemon session list` shows them).
