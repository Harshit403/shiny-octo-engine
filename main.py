import asyncio
import sqlite3
import logging
from telethon import TelegramClient
from telethon.errors import UsernameOccupiedError, FloodWaitError, SessionPasswordNeededError
from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest
from telethon.sessions import StringSession

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Telegram credentials
API_ID = 1234567          # Replace with your API ID
API_HASH = 'your_api_hash_here'  # Replace with your API hash
SESSION_STRING = ''       # Paste your session string here (get it from step 1)

# Database setup
DB_NAME = 'usernames.db'

def init_db():
    """Initialize SQLite database"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS monitored_usernames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            claimed BOOLEAN DEFAULT 0
        )
    ''')
    conn.commit()
    conn.close()

def add_username(username: str, user_id: int):
    """Add username to monitoring list"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO monitored_usernames (username, user_id) VALUES (?, ?)",
            (username.lstrip('@'), user_id)
        )
        conn.commit()
        logger.info(f"Added {username} for user {user_id}")
        return True
    except sqlite3.IntegrityError:
        logger.warning(f"Username {username} already being monitored")
        return False
    finally:
        conn.close()

def get_monitored_usernames():
    """Get all unclaimed usernames"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT username, user_id FROM monitored_usernames WHERE claimed = 0")
    results = cursor.fetchall()
    conn.close()
    return results

def mark_claimed(username: str):
    """Mark username as claimed"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE monitored_usernames SET claimed = 1 WHERE username = ?", (username,))
    conn.commit()
    conn.close()

# Initialize database
init_db()

# Create client with session string
client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)

@client.on(events.NewMessage(pattern=r'^@[\w\d_]{5,32}$'))
async def handle_username(event):
    """Handle incoming username messages"""
    username = event.message.message
    user_id = event.sender_id
    
    if add_username(username, user_id):
        await event.reply(f"✅ Added {username} to monitoring list!")
    else:
        await event.reply(f"⚠️ {username} is already being monitored")

async def check_and_claim():
    """Check all monitored usernames and claim available ones"""
    while True:
        try:
            usernames = get_monitored_usernames()
            logger.info(f"Checking {len(usernames)} usernames...")
            
            for username, user_id in usernames:
                try:
                    # Attempt to create channel with username
                    channel = await client(CreateChannelRequest(
                        title=f"Claimed: {username}",
                        about=f"Automatically claimed by Harshit's bot",
                        megagroup=False
                    ))
                    
                    # Try to set username
                    await client(UpdateUsernameRequest(
                        channel=channel.chats[0],
                        username=username
                    ))
                    
                    logger.info(f"✅ Successfully claimed @{username}!")
                    mark_claimed(username)
                    
                    # Notify user
                    try:
                        await client.send_message(
                            user_id,
                            f"🎉 Successfully claimed @{username}!\n"
                            f"Channel link: https://t.me/{username}"
                        )
                    except Exception as e:
                        logger.error(f"Failed to notify user {user_id}: {e}")
                        
                except UsernameOccupiedError:
                    logger.debug(f"❌ @{username} is still occupied")
                except FloodWaitError as e:
                    logger.warning(f"Flood wait: {e.seconds} seconds")
                    await asyncio.sleep(e.seconds)
                except Exception as e:
                    logger.error(f"Error checking @{username}: {e}")
            
            # Wait 30 minutes before next check
            await asyncio.sleep(1800)  # 30 minutes in seconds
            
        except Exception as e:
            logger.error(f"Monitoring loop error: {e}")
            await asyncio.sleep(60)  # Wait 1 minute before retrying

async def main():
    """Main function"""
    await client.start()
    logger.info("Userbot started successfully with session string!")
    
    # Start monitoring task
    asyncio.create_task(check_and_claim())
    
    # Keep the client running
    await client.run_until_disconnected()

if __name__ == '__main__':
    # Step 1: Generate session string (run once)
    if not SESSION_STRING:
        print("No session string found! Generating new session...")
        with TelegramClient(StringSession(), API_ID, API_HASH) as temp_client:
            print("\nYour session string:")
            print(temp_client.session.save())
            print("\n⚠️  Copy this string and paste it into SESSION_STRING variable")
            exit()
    
    # Step 2: Run main bot
    asyncio.run(main())
