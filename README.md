# Hideout Arcade

A Discord economy and mini-game bot built with Python and `discord.py`, supporting both hybrid slash commands and prefix commands with shortform aliases for making it more easier to use 

## Key Features
- **Hybrid Command System:** Slash commands and prefix commands with shortform aliases (`sh`, `rs`, `br`) and global `tree.sync()`.
- **Arcade & Economy Games:** Interactive game flows with upfront bet locking, cooldowns, and centralized error handling.
- **Persistent Storage:** SQLite database layer (`database.py`) for balances, inventory, and progression.
- **Safe Configuration:** Environment-driven secrets via `.env` (with `.env.example` template and `.gitignore` exclusions).

## Project Structure
- `main.py` — Bot entrypoint, hybrid/slash commands, game loops, and error handling.
- `database.py` — SQLite persistence helpers.
- `requirements.txt` — Python dependencies.
- `.env.example` — Example environment variable configuration.
- `.gitignore` — Excludes `.env`, SQLite database files, and Python cache artifacts.

## Local Setup
1. Clone the repository:
   ```bash
   git clone https://github.com/jenilkotecha04/hideout-arcade.git
   cd hideout-arcade
   ```
2. Install the dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill in your values.
4. Start the bot:
   ```bash
   python main.py
   ```