# Uninstall NetBoost

Do these steps in order.

## 1. Undo the Wi-Fi fix (optional)

If you used **Fix Wi-Fi** and want your old Wi-Fi values back, open **Check**
and press **Undo** first. The new values are safe to keep if you prefer them.

Undo needs the Wi-Fi backup from step 5, so do this before you delete it.

## 2. Turn off Start with Windows

Open **Settings** and untick **Start with Windows**.

Or run this in an admin PowerShell:

```powershell
schtasks /Delete /TN NetBoost /F
```

## 3. Quit NetBoost

Right-click the NetBoost icon in the tray, then click **Quit**.

## 4. Delete the app

Delete `NetBoost.exe`, or the `netboost` folder if you run it from source.

## 5. Delete its data

Press `Win + R`, paste `%APPDATA%\NetBoost`, press Enter, and delete the
folder. It holds:

- `settings.json`: your ping target
- `wifi_backup.json`: your Wi-Fi values from before Fix Wi-Fi (only there
  until you press Undo)
- `reports\`: match reports
- `logs\`: the app log

Files left by NetBoost 2, such as `profiles\` and `active_profile.txt`, can go
too.

## 6. Python packages (optional)

If you installed them only for NetBoost:

```powershell
pip uninstall PyQt5 PyQtGraph psutil pyinstaller -y
```

## Check that it is gone

- `schtasks /Query /TN NetBoost` says it cannot find the task.
- Device Manager > Network adapters > your Intel Wi-Fi > Advanced shows
  **Roaming Aggressiveness** and **MIMO Power Save** at the values you want.
