# FamilyPack — Self-Hosted Family Packing List PWA

A lightweight, mobile-first Progressive Web App (PWA) for managing family packing lists on your homelab with Docker and SQLite.

## Features
- **Family & Traveler Management**: Add adults, children, toddlers, and babies with custom roles and badge colors (either in the UI or via a local gitignored `.env` file).
- **Smart Quantity & Laundry Math**: Automatic `days + 1`, `ceil(days / 2)`, toddler 2x outfits/day, diaper buffer (`6/day + 6`), and a **Laundry available?** toggle that caps clothing at 6 days.
- **Live Weather + Historical Fallback (Open-Meteo)**: Free, zero-API-key geocoding and 16-day forecast; trips further than 16 days out automatically average the prior 2 years of historical weather, with a one-tap **Refresh Forecast** button before departure.
- **Foolproof Bag Tracking**:
  - **Sticky "Currently Packing Into" Bar**: Select a bag once, then tap checkboxes in rapid succession—every checked item is automatically stamped with that bag.
  - **One-Tap Bag Reassignment** & **By-Bag Manifest View** (printable/searchable list of everything inside each specific bag).
  - **Carry-On Guardrail**: Warns you if an item marked *Must be Carry-On* (meds, IDs, power bank, loveys, or delay contingency outfits) is assigned to a checked bag.
- **Air-Travel Overnight Delay Contingency**: Selecting *Fly (With Checked Bag)* automatically generates a **Carry-On Delay Contingency Kit** for every traveler (spare outfit + 24-hour toddler essentials) pre-assigned to carry-on luggage.
- **Optional Activity Tags, Transport & Lodging Modifiers**: Swim, Hiking, Fancy Dinner, Snow/Ski, Work, Baby Gear, plus Flying vs. Road Trip and Hotel vs. Rental/Camping rules.
- **Packing Stages & House Prep**: Filter by *Pack Early*, *Morning-Of / Last-Minute*, *House Prep*, *By Person*, or *By Bag*.
- **Post-Trip Feedback Loop**: Log forgotten items directly into your Master Catalog and track unused items over time.
- **Offline PWA Support**: Service worker caching + local offline mutation queue that syncs automatically when reconnected.

## Quick Start (Docker Compose)

1. *(Optional)* Copy `.env.example` to `.env` to auto-seed your family members on first boot (`.env` is gitignored so personal names are never committed):

```bash
cp .env.example .env
# Edit .env and set SEED_PEOPLE if desired, or simply add travelers in the Family tab.
```

2. Build and start the container:

```bash
docker compose up -d --build
```

Open `http://<your-homelab-ip>:8080` in your browser.

## Updating via Git

```bash
git pull
docker compose up -d --build
```

Your SQLite database in `./data/familypack.db` and your `.env` file are gitignored and preserved across updates.

## Installing as a PWA on Phones & Tablets
Browsers require **HTTPS** (or `localhost`) to install a PWA to the home screen and enable the Service Worker. Put FamilyPack behind your homelab reverse proxy (Caddy, Nginx Proxy Manager, Traefik, or Tailscale Serve) with TLS, then tap **Add to Home Screen** on Android/iOS.
