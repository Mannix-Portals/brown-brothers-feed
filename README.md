# Brown Brothers Automotive: Meta Vehicle Feed

Runs every day at 5 AM Eastern, scrapes the dealer's inventory, skips vehicles with no listed price, and publishes a CSV that Meta pulls into a vehicle catalog.

## One-time setup (about 20 minutes, free)

### 1. Create the GitHub repo
1. Sign in at github.com (use a shared Mannix account, not a personal one, so the feed survives staff changes).
2. Click **New repository**. Name it `brown-brothers-feed`. Set it to **Public** (required for the free feed URL; the data is public inventory anyway).
3. Click **uploading an existing file** and drag in everything from this folder, including the `.github` folder. If the browser skips the `.github` folder, create the file manually: **Add file > Create new file**, name it `.github/workflows/update-feed.yml`, and paste in its contents.
4. Click **Commit changes**.

### 2. Run it once by hand
1. Go to the **Actions** tab. If asked, click **I understand my workflows, go ahead and enable them**.
2. Click **Update vehicle feed > Run workflow**.
3. When it finishes (green check, 3 to 5 minutes), open `feed/last_run.txt` to see how many vehicles were included and which were skipped for having no price.

### 3. Your feed URL
```
https://raw.githubusercontent.com/YOUR-GITHUB-USERNAME/brown-brothers-feed/main/feed/brown-brothers-vehicles.csv
```
Open it in a browser to confirm it downloads.

### 4. Connect it to Meta
1. In **Commerce Manager**, create a catalog with type **Vehicles** (or open the existing one).
2. Go to **Catalog > Data sources > Add items > Data feed**.
3. Choose **Scheduled feed**, paste the URL above, set it to **Daily at 6:00 AM** (one hour after the scrape), currency USD.
4. After the first fetch, check **Catalog > Issues**. If Meta flags any column names or values, send the error text to whoever maintains the script; column names are set in `to_row()` in `scrape_inventory.py`.

## How it behaves
- **No price ("Request Price")**: vehicle is left out. It is added automatically once the dealer posts a price.
- **Sold vehicles**: disappear from the site, so they drop out of the next day's feed and Meta removes them.
- **Safety check**: if the scrape finds less than half of yesterday's vehicles (site down or redesigned), it keeps the old feed and the run fails. GitHub emails the account owner.
- **Manual refresh**: Actions tab > Update vehicle feed > Run workflow.

## Maintenance
- GitHub pauses scheduled workflows in public repos after 60 days without repo activity. The daily feed commit normally keeps it active, but check the Actions tab monthly.
- If the dealer changes website providers or the site layout changes significantly, the script will need updating.
