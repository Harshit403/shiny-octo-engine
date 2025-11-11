import asyncio
import sqlite3
import logging
from telethon import TelegramClient, events
from telethon.errors import UsernameOccupiedError, FloodWaitError, SessionPasswordNeededError, ChatAdminRequiredError
from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest, DeleteChannelRequest
from telethon.tl.functions.messages import DeleteHistoryRequest
from telethon.sessions import StringSession
import time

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
    # Add 'next_check_time' column if it doesn't exist
    try:
        cursor.execute("ALTER TABLE monitored_usernames ADD COLUMN next_check_time REAL DEFAULT 0")
    except sqlite3.OperationalError:
        # Column already exists
        pass

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS monitored_usernames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            claimed BOOLEAN DEFAULT 0,
            next_check_time REAL DEFAULT 0 -- Time when it's safe to check again
        )
    ''')
    conn.commit()
    conn.close()

def add_username(username: str, user_id: int):
    """Add username to monitoring list"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        # Insert with initial next_check_time as now
        cursor.execute(
            "INSERT INTO monitored_usernames (username, user_id, next_check_time) VALUES (?, ?, ?)",
            (username.lstrip('@'), user_id, time.time())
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
    """Get all unclaimed usernames that are ready to be checked"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    # Only get usernames where next_check_time is in the past or now
    cursor.execute("SELECT username, user_id, next_check_time FROM monitored_usernames WHERE claimed = 0 AND next_check_time <= ?", (time.time(),))
    results = cursor.fetchall()
    conn.close()
    return results

def get_all_monitored_usernames():
    """Get ALL monitored usernames for the /status command"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT username, claimed, next_check_time FROM monitored_usernames")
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

def update_next_check_time(username: str, delay_seconds: int):
    """Update the next check time for a username after a delay"""
    next_time = time.time() + delay_seconds
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE monitored_usernames SET next_check_time = ? WHERE username = ?", (next_time, username))
    conn.commit()
    conn.close()
    logger.info(f"Set next check time for @{username} to {time.ctime(next_time)}")

# Initialize database
init_db()

# Create client with session string
client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)

@client.on(events.NewMessage(pattern=r'^@[\w\d_]{5,32}$', incoming=True))
async def handle_username(event):
    """Handle incoming username messages from Saved Messages only"""
    # Check if the message is from the Saved Messages (user's own chat ID)
    if event.is_private and event.sender_id == event.chat_id:
        username = event.message.message
        user_id = event.sender_id # Should be the same as event.chat_id

        if add_username(username, user_id):
            await event.reply(f"✅ Added {username} to monitoring list!")
        else:
            await event.reply(f"⚠️ {username} is already being monitored or claim process initiated.")
    else:
        # Optionally, ignore messages from other chats or send a private reminder
        # Avoid sending messages to random chats
        pass

@client.on(events.NewMessage(pattern='/status', incoming=True))
async def handle_status(event):
    """Handle the /status command from Saved Messages only"""
    if event.is_private and event.sender_id == event.chat_id:
        all_usernames = get_all_monitored_usernames()
        if not all_usernames:
            await event.reply("📋 No usernames are currently being monitored.")
            return

        status_lines = ["📋 **Monitored Usernames Status:**"]
        for username, claimed, next_check_time in all_usernames:
            status = "✅ Claimed" if claimed else "⏳ Monitoring"
            if not claimed and next_check_time > time.time():
                status = f"⏳ Waiting (until {time.ctime(next_check_time)})"
            status_lines.append(f"- `{username}`: {status}")
        
        status_message = "\n".join(status_lines)
        await event.reply(status_message)
    else:
        # Ignore /status from other chats
        pass


async def attempt_claim(client_instance, username, user_id):
    """Attempt to claim a single username."""
    channel_created = False
    channel_entity = None
    try:
        # Attempt to create channel with username
        logger.info(f"Attempting to create channel for @{username}...")
        result = await client_instance(CreateChannelRequest(
            title=f"Claimed: {username}",
            about=f"Automatically claimed by bot",
            megagroup=False
        ))
        channel_entity = result.chats[0]
        channel_created = True
        logger.info(f"Channel created with ID {channel_entity.id} for potential username @{username}.")

        # Try to set username
        logger.info(f"Attempting to set username @{username} on the new channel...")
        await client_instance(UpdateUsernameRequest(
            channel=channel_entity,
            username=username
        ))

        logger.info(f"✅ Successfully claimed @{username}!")
        mark_claimed(username)

        # Notify user in Saved Messages
        try:
            await client_instance.send_message(
                "me", # Send to Saved Messages
                f"🎉 Successfully claimed @{username}!\n"
                f"Channel link: https://t.me/{username}\n"
                f"ID: {channel_entity.id}" # Include channel ID for reference
            )
        except Exception as e:
            logger.error(f"Failed to notify user about success for {username}: {e}")

    except UsernameOccupiedError:
        logger.info(f"❌ @{username} is still occupied.")
        # Update next_check_time to now so it's checked again in the main loop
        update_next_check_time(username, 0)
        
        # Clean up: Delete the channel if it was created but username was occupied
        if channel_created and channel_entity:
             try:
                 logger.info(f"Deleting channel {channel_entity.id} for @{username} as username is occupied.")
                 await client_instance(DeleteChannelRequest(channel=channel_entity))
                 logger.info(f"Deleted channel {channel_entity.id} for @{username}.")
             except Exception as e_del:
                 logger.error(f"Failed to delete channel {channel_entity.id} for @{username}: {e_del}")

    except FloodWaitError as e:
        wait_time = e.seconds
        logger.warning(f"FloodWaitError for @{username}: Need to wait {wait_time} seconds.")
        # Send message to Saved Messages about the wait
        try:
            await client_instance.send_message(
                "me", # Send to Saved Messages
                f"⏳ FloodWait for @{username}: Need to wait {wait_time} seconds. Will retry automatically after the wait."
            )
        except Exception as e_msg:
            logger.error(f"Failed to notify user about FloodWait for {username}: {e_msg}")

        # Update the database with the next check time
        update_next_check_time(username, wait_time)

        # Clean up: Delete the channel if it was created before the FloodWait
        if channel_created and channel_entity:
             try:
                 logger.info(f"Deleting channel {channel_entity.id} for @{username} due to FloodWait.")
                 await client_instance(DeleteChannelRequest(channel=channel_entity))
                 logger.info(f"Deleted channel {channel_entity.id} for @{username} due to FloodWait.")
             except Exception as e_del:
                 logger.error(f"Failed to delete channel {channel_entity.id} for @{username} due to FloodWait: {e_del}")

        # Schedule a task to try again after the wait time
        logger.info(f"Scheduling retry for @{username} in {wait_time} seconds.")
        client_instance.loop.create_task(schedule_retry(username, user_id, wait_time))
    except Exception as e:
        logger.error(f"Unexpected error claiming @{username}: {e}")
        # Update next_check_time to now so it's checked again soon, or implement a backoff strategy
        update_next_check_time(username, 0)
        
        # Clean up: Delete the channel if it was created but an error occurred
        if channel_created and channel_entity:
             try:
                 logger.info(f"Deleting channel {channel_entity.id} for @{username} due to error: {e}")
                 await client_instance(DeleteChannelRequest(channel=channel_entity))
                 logger.info(f"Deleted channel {channel_entity.id} for @{username} due to error: {e}")
             except Exception as e_del:
                 logger.error(f"Failed to delete channel {channel_entity.id} for @{username} due to error: {e_del}")

async def schedule_retry(username, user_id, delay_seconds):
    """Wait for the specified delay and then trigger another check."""
    await asyncio.sleep(delay_seconds)
    logger.info(f"Retry delay over for @{username}. Checking again.")
    # This will trigger the main loop to pick it up again during its next iteration
    # Or, call attempt_claim directly if preferred for immediate retry attempt
    # For now, just update the time so the main loop picks it up
    update_next_check_time(username, 0)

async def check_and_claim():
    """Check all monitored usernames and claim available ones."""
    while True:
        try:
            # Get usernames that are ready to be checked (next_check_time is now or in the past)
            usernames = get_monitored_usernames()
            if usernames:
                logger.info(f"Checking {len(usernames)} usernames ready for check...")
                tasks = []
                for username, user_id, _ in usernames: # next_check_time is already verified
                    # Create a task for each username check to run concurrently
                    task = attempt_claim(client, username, user_id)
                    tasks.append(task)

                if tasks:
                    # Wait for all current checks to finish before the next cycle
                    await asyncio.gather(*tasks, return_exceptions=True)
            else:
                logger.debug("No usernames ready to check.")

            # Wait 1 minute before checking the list again for potentially ready usernames
            await asyncio.sleep(60)

        except Exception as e:
            logger.error(f"Monitoring loop error: {e}")
            await asyncio.sleep(60) # Wait 1 minute before retrying the loop itself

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
