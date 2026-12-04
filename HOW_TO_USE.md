# How to Use NetBoost

## The first time

1. Run `NetBoost.exe`. Click **Yes** on the admin popup.
2. Open **Settings** and tick **Start with Windows**. From now on NetBoost
   starts in the tray when you sign in, with no popup.
3. Open **Check** and press **Run check**. Fix anything shown in orange or red.
4. If the check says **Wi-Fi settings can be better**, press **Fix Wi-Fi** now,
   outside a match. Wi-Fi drops for about 10 seconds. You only need to do this
   once. If a driver update puts the old values back, the check tells you.

## Every time you play

1. Start Valorant. NetBoost sees it and runs the check by itself.
2. If something needs fixing, a notification says what. Click it to open the
   Check screen, and fix it before you queue.
3. Play. NetBoost watches your ping quietly. There are no popups during a
   match.
4. Close Valorant. A **Match report ready** notification shows the result.
   Click it to see the report in **Live**. Press **Open** for the full report.

The report covers the whole time the game was open, so one report can hold
several matches.

## Reading the match report

The last line of the report says where the problems came from:

| The report says | What to do |
|---|---|
| No ping problems found | Nothing. The connection was stable. |
| The connection was steady | Nothing. There were only a few ping spikes (at most about one every 3 minutes) and no lost packets. Every internet connection has those. |
| Most problems happened past your router | Your Wi-Fi was fine. Your internet provider or the route to the game server caused it. Send the report to your provider, or try another time of day. |
| Most problems happened on your Wi-Fi or router | Pause downloads on other devices, move closer to the router, use the 5 GHz network, or restart the router. |
| Problems came from both | Fix the Wi-Fi side first, then play again and compare. |
| Could not ping your router | NetBoost couldn't measure the router, so it can't tell where the problems came from. |

Each problem in the report has a time, a type (ping spike, packet loss or no
replies) and where it happened.

## The Live screen

| Badge | Green | Orange | Red |
|---|---|---|---|
| Ping | up to 60 ms | up to 100 ms | over 100 ms |
| Jitter | up to 10 ms | up to 25 ms | over 25 ms |
| Loss (last 10 s) | 0% | up to 5% | over 5% |
| Router | up to 10 ms | up to 30 ms | over 30 ms |

The router badge only works while a game is open.

The **Stable Ping Guard** line under the badges says what the guard sees: it
first learns your normal ping, then says the ping is stable, spiking, losing
packets, or getting no replies.

**Diagnose ping** is for when ping feels bad and you want to know why. It takes
up to a minute and says which part is slow: your Wi-Fi, your internet line, or
the route.

## Ping target

NetBoost pings `1.1.1.1` (Cloudflare) by default. You can change it in
**Settings**, but not while a game is open.

## The tray icon

| Color | Meaning |
|---|---|
| Grey | No ping yet |
| Green | Ping OK |
| Red | No replies, or the guard sees ping problems |

Right-click the icon for **Open NetBoost**, **Run check** and **Quit**.
Closing the window only hides it.

## Undo the Wi-Fi fix

Open **Check** and press **Undo**. Your old Wi-Fi values come back, and Wi-Fi
drops for about 10 seconds.

## What NetBoost never does

- It never touches the game process.
- It never changes anything while a game is open.
- The only change it makes is Fix Wi-Fi, only when you press it, and Undo
  takes it back.
