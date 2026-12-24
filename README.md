# Williams Remote

**A big-button, touch-screen YouTube remote for children who find a normal TV remote hard to use.**

Williams Remote turns a tablet (iPad or Android) into a simple remote for the YouTube app on your TV. Instead of pressing small buttons and steering around menus, your child taps big thumbnails to choose what plays next on the TV.

It was made by a parent for a child who has limited hand movement and can't grip a remote, but uses an iPad well. It's shared free for other families, especially SEN families, to use and adapt.

**Make it your child's own:** you choose what the remote is called (e.g. *Sam's Remote*) and its address on your home network (e.g. `http://sams-remote.local`). "Williams Remote" is just the name of the project.

![The remote on a tablet](docs/remote.png)

## What it does

- **Big thumbnails of what to watch next.** These are the same "up next" choices YouTube shows on the TV, but on the tablet, so nothing pops up over the video.
- **One-tap controls:** Start again (back to the beginning), Play/Pause, and Next in a playlist.
- **Playlists open in a pop-out list, in order.** Choose **Play all**, or start from any video.
- **Search** with suggestions as you type, plus buttons for your child's **recent searches**, so there's less typing.
- **Shortcut buttons** that you set up, e.g. "🦁 Animals" or "🔤 ABC". Each runs a search with one tap, and they work even before anything is playing.
- **Home** shows your child's YouTube recommendations, if you sign in (optional).
- **Several TVs.** Save the living room, a bedroom, or a hotel when travelling, and switch between them.
- **Fun backgrounds**, including a colourful **Alphabet** theme, or your own photo. Thumbnails come in three sizes.
- **Designed to be hard to break by accident.** Settings live on a separate grown-ups' page, and switching TVs means holding a button for 2 seconds.

| Playlist pop-out | Search |
|---|---|
| ![Playlist pop-out](docs/playlist.png) | ![Search](docs/search.png) |

## How it works (in one paragraph)

A small, cheap computer (a **Raspberry Pi**) sits at home on your Wi-Fi. The tablet shows the remote as a web page served by the Pi. The Pi talks to the **YouTube app on your TV** using YouTube's "Link with TV code" feature, the same link YouTube's own phone app uses to control a TV. No app store, no developer account and no monthly fees. Everything stays on your home network, apart from the Pi talking to YouTube.

---

## What you need

| Item | Notes |
|---|---|
| **Raspberry Pi Zero 2 W** (recommended) | Small, cheap and plenty fast. A Raspberry Pi 3, 4 or 5 also works. An original Pi Zero W works but is slow to set up. A Pi Zero **without "W"** has no Wi-Fi and won't work on its own. |
| **Power supply for the Pi** | The official Raspberry Pi supply for your model (the Zero 2 W uses micro-USB). Leave it plugged in all the time. |
| **microSD card, 8 GB or bigger** | Any decent brand. It will be wiped. |
| **A case for the Pi** (optional) | Keeps it tidy behind the TV. |
| **A tablet with a modern web browser** | **iPad** on iPadOS 15 or later (Safari), or an **Android tablet** with Chrome. Old iPads stuck on iOS 12 or earlier (e.g. the first iPad mini) won't work. |
| **A TV with the YouTube app** | The TV's YouTube app must have **Settings → Link with TV code**. Most smart TVs, Fire TV, Chromecast/Google TV and games consoles have this. It was built and tested on a **Hisense** TV. |
| **Home Wi-Fi** | The Pi Zero only uses **2.4 GHz** Wi-Fi. Most home routers offer both. |
| **A computer** (Mac, Windows or Linux) | Only for setting up the SD card, and once to sign in to YouTube (optional). |

---

## Setting it up on a Raspberry Pi

This takes about 10 minutes of your time, then about 20 minutes of the Pi installing everything by itself.

### Step 1: Download this project

On this GitHub page, click the green **Code** button → **Download ZIP**, then unzip it.
You get a folder called `williams-remote-main`. **Rename it to `williams-remote`.** Keep this exact folder name, even though you'll give the remote your own name. The installer looks for it.

### Step 2: Prepare the SD card with Raspberry Pi Imager

1. Install **Raspberry Pi Imager** from <https://www.raspberrypi.com/software/> and open it.
2. **Device:** choose your Raspberry Pi (e.g. *Raspberry Pi Zero 2 W*).
3. **Operating system:** *Raspberry Pi OS (other)* → **Raspberry Pi OS Lite (64-bit)**.
   (Choose the 32-bit Lite version only for an original Pi Zero W.)
4. **Storage:** choose your SD card. Double-check it's the right drive.
5. When Imager offers **customisation**, set:
   - **Hostname:** this becomes the remote's address. Choose something like `sams-remote`, using only lowercase letters, numbers and hyphens, with no spaces or apostrophes. **Write it down.** Your address will be `http://sams-remote.local`.
     (The rest of this guide uses `sams-remote` as the example. Swap in the name you chose.)
   - **Username and password:** anything you like. Write them down.
   - **Wi-Fi:** your home Wi-Fi name and password (2.4 GHz).
   - **Locale / time zone / keyboard:** your country.
   - **SSH:** turn it on (password login). It's only needed if something goes wrong.
6. Write the card.

### Step 3: Add Williams Remote to the card

When writing finishes, take the SD card out and put it back in. A drive called **bootfs** appears.

1. **Copy the whole `williams-remote` folder** from Step 1 onto **bootfs**.
2. On **bootfs**, open the file called **`user-data`** in a plain text editor (TextEdit on Mac, Notepad on Windows).
3. Find the section that starts with `runcmd:`. Underneath its existing line (usually `- [ systemctl, enable, --now, ssh ]`), add this line, indented the same way:

   ```yaml
     - [ bash, /boot/firmware/williams-remote/install.sh ]
   ```

   If there's **no** `runcmd:` section, add these two lines at the very end of the file instead:

   ```yaml
   runcmd:
     - [ bash, /boot/firmware/williams-remote/install.sh ]
   ```

4. While you're in that file, check that the `hostname:` line says the name you chose (e.g. `sams-remote`) and has no typing mistakes.
5. Save the file and **eject** the card properly.

> **Tip (Mac):** TextEdit may try to save "smart quotes" or rich text. Use **Format → Make Plain Text** before saving.

> **Changing the address later:** connect over SSH (see Troubleshooting), run `sudo raspi-config` → *System Options* → *Hostname*, then reboot.

### Step 4: First boot

1. Put the card in the Pi and plug in the power (on a Pi Zero, use the port marked **PWR**).
2. **Wait about 20 minutes.** The Pi joins your Wi-Fi, then downloads and installs everything. On an original Pi Zero W, allow up to 45 minutes. You don't need a screen or keyboard.
3. From then on, it starts by itself every time the Pi is powered on.

### Step 5: Open the remote on the tablet

1. On the tablet's browser, go to **http://sams-remote.local**, using the hostname you chose in Step 2.
   - **Android:** some Android devices don't understand `.local` addresses. If the page won't open, find the Pi's IP address in your router's app or web page (it's listed under the hostname you chose), and use that instead, e.g. `http://192.168.1.50`.
2. The first time, it asks three things:
   - **What the remote is called**, e.g. *Sam's Remote*. This shows as the title on the tablet, under the Home Screen icon, and on the TV when it connects. You can change it later on the settings page.
   - **A name for this TV**, e.g. *Living room*.
   - **The TV code.** On the TV, open **YouTube → Settings → Link with TV code**, type the code into the tablet, and tap **Link**.
3. Start any video on the TV. The choices appear on the tablet.

---

## Make it feel like an app on the tablet

**iPad (Safari):** open the remote, tap **Share → Add to Home Screen**, and make sure **Open as Web App** is on. The icon is labelled with the name you chose, and it opens full screen with no address bar. You can edit the label before tapping **Add**.

**Android (Chrome):** open the remote, tap the **⋮** menu → **Add to Home screen** (or **Install app**).

Useful tablet settings for children:

- **iPad – Guided Access** (*Settings → Accessibility → Guided Access*): locks the iPad to the remote so it can't be closed by accident.
- **iPad – Touch Accommodations** (*Settings → Accessibility → Touch*): can ignore repeated touches, or ask for a short hold before a touch counts. These are adjustable for your child's needs.
- **Android – Screen pinning / App pinning** (*Settings → Security*): locks the tablet to one app.

---

## The grown-ups' settings page

Open **https://sams-remote.local/setup** (your hostname + `/setup`) on any computer, phone or tablet at home.

Your browser will warn that the connection or certificate *"isn't private"* or *"isn't trusted"*. That's expected: the Pi makes its own security certificate, and browsers only fully trust certificates from public authorities. The connection **is** encrypted. Choose **Advanced → Proceed** (or *Visit this website*).

![The setup page](docs/setup.png)

On the settings page you can:

- Change the **name** of the remote
- **Sign in to YouTube** (optional, see below)
- Choose a **background** (Midnight, Ocean, Space, Forest, Sunset, Alphabet, Candy) or upload **your own photo**
- Pick the **thumbnail size** (Small, Medium, Large)
- Add, reorder and remove **shortcut buttons**
- **Clear recent searches**

Changes show up on the tablet within a few seconds, without needing a reload.

**To switch, add, rename or remove TVs:** on the remote, **press and hold the small TV icon** (top right) for 2 seconds.

---

## Linking to YouTube

There are two separate links, and only the first is required.

### 1. Linking to the TV (required)

This lets the remote control the YouTube app on the TV. On the TV, go to **YouTube → Settings → Link with TV code**, and enter the code on the remote's first screen (or under *hold TV icon → + Add a new TV*). The YouTube app must be **open on the TV** for the remote to work.

### 2. Signing in to a YouTube account (optional)

Without signing in, the thumbnails are YouTube's general suggestions for whatever's playing. If you sign in with **the same account the TV uses**, the choices match what the TV suggests, and the **Home** tab shows your child's recommendations.

The settings page walks you through it. In short: on a computer, open a private window, sign in to youtube.com, open the browser's Developer Tools, use **Copy as cURL** on the page request, and paste it into the settings page. Then close the private window **without signing out**.

**Please read before signing in:**

- What you paste contains a **sign-in cookie**. It works like a password for that Google account. It's kept only on your Pi, in a file that only the remote's own service user can read. It's never sent anywhere except to YouTube.
- **Strongly recommended:** use a **separate Google account just for your child's YouTube** (for example one under Google Family Link, or a separate member of a YouTube Premium Family plan). Sign the TV into that account, and use that account here. Then your main Google account (email, photos and so on) is never involved.
- The cookie usually lasts for months. If the choices stop matching the TV, repeat the steps. You can remove it at any time with **Sign out** on the settings page.

---

## Testing on a computer instead of a Pi

You can run Williams Remote on a Mac, Windows or Linux computer to try it before buying a Pi. The computer must stay on while it's used.

1. Install **Python 3.10 or newer** (from python.org) and **Node.js 20 or newer** (from nodejs.org).
2. Open a terminal in the `app` folder and run:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   npm install
   ./start.sh                         # Windows: start.bat
   ```

3. On the tablet, go to `http://<your-computer's-IP-address>:8765`.
   The settings page is `http://localhost:8765/setup` on that computer.

On a Mac, if linking the TV fails with a certificate error, run the *Install Certificates* command that comes with Python, found in *Applications → Python 3.x*.

---

## Troubleshooting

| Problem | What to try |
|---|---|
| `sams-remote.local` (your address) won't open | Wait the full 20 minutes after first boot. Check the Pi's green light is flickering. Make sure the tablet is on the same Wi-Fi. On Android, use the Pi's IP address instead (see Step 5). |
| "Connecting to TV… (is YouTube open?)" | Open the YouTube app on the TV. The remote reconnects within a few seconds. |
| TV code doesn't work | Codes expire after a few minutes, so get a fresh one from the TV. |
| Choices don't match the TV | Sign in on the settings page with the **same** account and profile as the TV. |
| It stopped working after a while | YouTube changes things from time to time. Updating usually fixes it (see below). |

**Checking the Pi over SSH** (Mac Terminal or Windows PowerShell):

```bash
ssh <your-username>@sams-remote.local                     # use your hostname
sudo tail -40 /var/log/williams-remote-install.log         # did the install finish?
sudo journalctl -u williams-remote -u williams-feed -n 50  # what is the remote doing?
```

## Updating

Download the latest ZIP from this page, copy the new `williams-remote` folder onto the SD card's **bootfs** (replacing the old one), put the card back and power on. Then connect over SSH and run:

```bash
sudo bash /boot/firmware/williams-remote/install.sh
```

Your saved TVs, sign-in, shortcuts and background are kept.

---

## Privacy

- Williams Remote has **no accounts, no tracking, no adverts and no analytics**. It doesn't send anything to the project's authors.
- Everything it stores (linked TVs, optional YouTube sign-in, shortcuts, recent searches, background photo) stays **on your own Pi**.
- The only outside service it talks to is **YouTube**, to control the TV and fetch thumbnails, suggestions and search results.
- The remote page has no password. Anyone on your home Wi-Fi could open it and control YouTube on the TV, just like anyone in the room could pick up a normal remote. They **can't** read your YouTube sign-in: the settings page never shows it back, and it can only be saved over an encrypted connection.

---

## Important: disclaimer, licence and trademarks

**Please read this before using or sharing Williams Remote.**

- **No warranty.** Williams Remote is free software, provided **"as is", with no warranty of any kind**, express or implied. You use it entirely **at your own risk**. To the fullest extent the law allows, the authors and contributors are **not liable** for any loss or damage of any kind arising from using it, including damage to devices, loss of data, or problems with any Google/YouTube account. See sections 15 and 16 of the [LICENSE](LICENSE) for the full legal wording.
- **Not an official or certified product.** Williams Remote is an independent hobby project made by a parent. It is **not** a medical device or certified assistive technology, and it isn't made, endorsed, sponsored or supported by **YouTube, Google, Raspberry Pi Ltd, Hisense** or any other TV maker.
- **Unofficial YouTube interfaces.** It uses unofficial interfaces to YouTube, through the open-source libraries listed below. They could change or stop working at any time without notice. **You are responsible for making sure your use complies with YouTube's Terms of Service** and the laws where you live.
- **Supervision.** As with any screen or YouTube use, please supervise children. Use YouTube's own parental controls (for example a supervised Google account) to decide what content is suitable. Williams Remote doesn't filter content.
- **Trademarks.** YouTube is a trademark of Google LLC. Raspberry Pi is a trademark of Raspberry Pi Ltd. Hisense is a trademark of Hisense Co., Ltd. iPad and Safari are trademarks of Apple Inc. Android and Chrome are trademarks of Google LLC. These names are used only to describe what Williams Remote works with.

### Licence

Copyright © 2026 The Williams Remote contributors.

Williams Remote is licensed under the **GNU General Public License v3.0 or later** ([GPL-3.0-or-later](LICENSE)).

In plain English: you're free to **use, copy, share and change** it, including for others. If you share a changed version, you must share your source code under the same licence, keep these notices, and mark your changes as yours. The full licence in the [LICENSE](LICENSE) file is the legal text; this summary isn't.

### Built with

Williams Remote stands on the shoulders of these open-source projects, each under its own licence:

- [pyytlounge](https://github.com/FabioGNR/pyytlounge) (MIT): talks to the YouTube app on the TV
- [YouTube.js / youtubei.js](https://github.com/LuanRT/YouTube.js) (MIT): suggestions, search, playlists and home feed
- [aiohttp](https://github.com/aio-libs/aiohttp) (Apache-2.0): the web server
- [truststore](https://github.com/sethmlarson/truststore) (MIT): uses the system's trusted certificates

---

*Made with love for William, and for every child who deserves a remote that works for them.* 💛
