import asyncio
import datetime
import difflib
import random
import threading
import discord
import custom_types;
from discord.ext import tasks
import commands.commands as commands
import command_handler
from command_handler import Context, Command, Uncontested, Loop, Scheduled
from custom_types import Neighbor
import commands.commands as commands
from importlib import reload as sync
from id_bundle import FF
from phoenix_bundle import PHOENIX
import time
from persistence.rolodex import Rolodex
from commands.counting_game import CHANNEL_ID as COUNTING_CHANNEL_ID, route_message as route_counting_message, start_counting_game

rolodex = None


def get_rolodex():
    global rolodex
    if rolodex is None:
        rolodex = Rolodex()
    return rolodex


"""
Greg 3.0!
Author: Lincoln Edsall

This script serves as the overhead controller for the client. 
It sets up the intents, listens for events, and prepares the command file.

persistent_types.py defines types such as Neighbor, Item, and Expectation
	which Greg relies on to allow information to persist
command_handler.py is where commands are wrapped, and run based off listeners events here
commands.py is where all commands are defined
id_bundle.py provides a list of role, channel, and other relevant ids for FF discord server
"""

# meta data and intents _____
version = "3.2"
intents = discord.Intents.all();
intents.message_content = True;
intents.members = True;
playing = discord.Game(name="$harvest once per hour!")
client = discord.Client(intents=intents,activity = playing);
RUN_AUTO_COMMANDS = True;
# ___________________________

# loop = asyncio.get_event_loop();
# loop.create_task(command_handler.handle_response_queue());
# loop.run_forever();
# response_thread = threading.Thread(target=command_handler.handle_response_queue)
# response_thread.start();
# asyncio.run(command_handler.handle_response_queue());

#Written with assistance from chatGPT
def is_within_dates(start_date, end_date=None):
    current_date = datetime.datetime.now().date()
    start_date = datetime.datetime(current_date.year, *start_date).date() if len(start_date) == 2 else datetime.datetime(*start_date).date()
    if end_date:
        end_date = datetime.datetime(current_date.year, *end_date).date() if len(end_date) == 2 else datetime.datetime(*end_date).date();

    if end_date:
        return start_date <= current_date <= end_date
    else:
        return current_date >= start_date

if is_within_dates((11,9),(12,31)):
    codes = {
        "&FFP_LOGO": "<:farmmas_ffp_logo:1170071905089368075>",
        "&FF_LOGO": "<:farmmas_ff_logo:1170071779037945907>",
        "&FFJ_LOGO": "<:farmmas_ffj_logo:1170071826517467136>",
        "&FFG_LOGO": "<:farmmas_ffg_logo:1173333335876050985>",
        "&FFR_LOGO": "<:farmmas_ffr_logo:1170071889029386404>",
        "&FFP_TAG": "{codes['&FFR_TAG']}",
        "&FF_TAG": "#9UPRVCUR",
        "&FFJ_TAG": "#PC8VCJ8Q",
        "&FFG_TAG": "TBD",
        "&FFR_TAG": "#L92LUVQJ",
    }
else:
    codes = {
        "&FFP_LOGO": "<:ff_logo:1111011971953872976>",
        "&FF_LOGO": "<:ff_logo:1111011971953872976>",
        "&FFJ_LOGO": "<:ffj_logo:1111011976320122880>",
        "&FFG_LOGO": "<:ffg_logo:1173332572642754560>",
        "&FFR_LOGO": "#L92LUVQJ",
        "&FFP_TAG": "{codes['&FFR_TAG']}",
        "&FF_TAG": "#9UPRVCUR",
        "&FFJ_TAG": "#PC8VCJ8Q",
        "&FFG_TAG": "TBD",
        "&FFR_TAG": "{codes['&FFR_TAG']}",
    }

# This listener is called when the client becomes "ready". Unfortunately, this is called when the code is first run but can also be called
    # randomly based on stuff happening behind the scenes in the Discord api. So, it's not a great way of doing something every time the bot comes online
@client.event
async def on_ready():
    print("All systems go!");
    if COUNTING_CHANNEL_ID != CHANNEL_ID_DONT_RESPOND:
        await start_counting_game(client)
    # Observe cached members; cache absence alone must not imply a departure.
    for guild in client.guilds:
        for member in guild.members:
            get_rolodex().observe_member(member)
    if RUN_AUTO_COMMANDS and reaction_roles_enabled() and not repair_reaction_roles.is_running():
        repair_reaction_roles.start()
    if RUN_AUTO_COMMANDS and not council_calendar_announcements.is_running():
        council_calendar_announcements.start()
    if not manage_timed_commands.is_running():
        manage_timed_commands.start();
    if not manage_scheduled_commands.is_running():
        manage_scheduled_commands.start();
    for guild in client.guilds:
        if guild.id == 647883751853916162:
            await guild.get_member(client.user.id).edit(nick=f"Greg");
            print("now")
        
            farmmas = await guild.fetch_channel(784803565151453214);
            
            
            # won = [
            #     848745573447499867,
            #     346934600007811073,
            #     516969515486019604,
            #     357435553685307392,
            #     1133914166772649984,
            #     540254243374891018,
            #     913823853787119639,
            #     238621448678146048,
            #     416389485790756877,
            #     644219398537740288,
            #     686650098939330694,
            #     354015059434799105,
            # ]

            # messages = [await farmmas.fetch_message(1187168095480074321)]
            # messages.append(await farmmas.fetch_message(1187168097224896572));
            # messages.append(await farmmas.fetch_message(1187168098307027055));
            # messages.append(await farmmas.fetch_message(1187168099540156449));
            
            # for message1 in messages:
            #     user_ids = set()  # Using a set to avoid duplicate IDs

            #     # Iterate over each reaction in the message
            #     for reaction in message1.reactions:
            #         # Iterate over each user who reacted with this emoji
            #         async for user in reaction.users():
            #             user_ids.add(user.id) 
                
            #     NH_roles = [
            #         1024052938752151552,
            #         656112994392080384,
            #         689928709683150909,
            #         1173325157767589988,
            #         1034248720058945577,
            #     ]
                
            #     while True:
            #         rand = random.choice(list(user_ids))
                    
            #         if rand in won:
            #             continue
                    
            #         user = await guild.fetch_member(rand)
            #         role_ids = [role.id for role in user.roles]
            #         if FF.leaders_role in role_ids:
            #             continue
            #         for r in NH_roles:
            #             if r in role_ids:
            #                 break
            #         else:
            #             continue
                    
            #         break
                    
            #     print("Here")
            #     print(rand);
            
            
            
            # message1 = "**Bonus Day Gift 1: Uncollected SEM Set*\n\n"
            # message1 += "> On the bonus day of Farmmas the Council gave to me... an uncollected set of SEMs!!\n"
            # message1 += "> \n"
            # message1 += "> React to this message to enter the giveaway."
            # await farmmas.send(message1);
            
            # message1 = "**Bonus Day Gift 2: Festive Basket**\n\n"
            # message1 += "> On the bonus day of Farmmas the Council also gave to me... an uncollected festive basket (50 items)!! Includes: red scards, gingerbread cookies, and some other stuff idk\n"
            # message1 += "> \n"
            # message1 += "> React to this message to enter the giveaway."
            # await farmmas.send(message1);
            
            # message1 = "**Bonus Day Gift 3: Sushi + Pasta Bundle**\n\n"
            # message1 += "> On the bonus day of Farmmas the Council also also gave to me... 50 assorted sushi and pasta!!\n"
            # message1 += "> \n"
            # message1 += "> React to this message to enter the giveaway."
            # await farmmas.send(message1);
            
            # message1 = "The winner of **Day 12 Gift 1: Farm Pass** is <@437163344525393920>. Congratulations! Please use <#1033207181857800242> to collect."
            # await farmmas.send(message1)
            
            # message1 = "The winner of **Day 12 Gift 2: Farm Pass** is <@167006983986085888>. Congratulations! Please use <#1033207181857800242> to collect."
            # await farmmas.send(message1)
            
            # message1 = "The winner of **Day 12 Gift 3: Farm Pass** is <@718586817204715690>. Congratulations! Please use <#1033207181857800242> to collect."
            # await farmmas.send(message1)
            
            # message1 = "The winner of **Day 12 Gift 4: $20 Gift Card** is <@774352602678558790>. Congratulations! Please use <#1033207181857800242> to collect."
            # await farmmas.send(message1)
            
            
        print(f'Logged in as {client.user.name} ({client.user.id})')
        

    # Iterate through all members
    # role_ids_A = [1024052938752151552, 656112994392080384, 689928709683150909, 1173325157767589988, 1034248720058945577]

    # # List of role IDs to exclude (B)
    # role_ids_B = [1175507670015422574, 1175507733500403824, 1175507776856920115, 1175507800697352273, 1175507823984132126, 1175507870431846460]

    # # Iterate through all members
    # for guild in client.guilds:
    #     for member in guild.members:
    #         # Check if the member has any role in list A
    #         roles_A = [role for role in member.roles if role.id in role_ids_A]

    #         # Check if the member does not have any role in list B
    #         roles_B = [role for role in member.roles if role.id in role_ids_B]
            
    #         if roles_A and not roles_B:
    #             # Print member and the roles from list A they have
    #             print(f"{member.display_name} has roles {', '.join(role.name for role in roles_A)}")


    # # Get all the channels in the server
    # channels = client.get_guild(PHOENIX.guild).channels;

    # # Open the output file in append mode
    # with open("messages.txt", 'w') as f:
    #     f.write(f'Search results for "{"Friendly Farmers"}"\n\n')

    #     # Loop through each channel in the server
    #     for channel in channels:
    #         # Only look at text channels
    #         if isinstance(channel, discord.TextChannel):
    #             print(f'Searching in {channel.name} ({channel.id})')

    #             # Get the messages from the last 7 days
    #             async for message in channel.history(limit=None, after=datetime.datetime.now() - datetime.timedelta(days=30)):
    #                 # Check if the message contains the keyword
    #                 if "Friendly Farmers".lower() in message.content.lower() or "ff".lower() in message.content.lower():
    #                     f.write(f'{message.created_at} - {message.author.name} ({message.author.id}) - {message.content}\n')
    #                     f.write(f'Sent in #{message.channel.name} ({message.channel.id})\n\n')

    print('Search complete')

@client.event
async def on_message(message):
    if message.channel.id != CHANNEL_ID_DONT_RESPOND and route_counting_message(message):
        return
    if message.content == "$sync" and message.author.id == 355169964027805698:
        sync(custom_types)
        sync(command_handler);
        sync(commands);
        await message.channel.send("Done! Modules synced");
    
    from commands.reaction_roles import reaction_roles
    reaction_roles.invalidate(getattr(message.guild, "id", None), message.channel.id)
    if message.author.bot:
        if message.guild is not None and message.channel.id != CHANNEL_ID_DONT_RESPOND:
            await commands.hype_announcement_reactions(message)
        return;
    # if not message.guild.id == 647883751853916162:
    #     return;
    context = Context(message=message);
    neighbor = Neighbor(message.author.id, message.guild.id);
    
    # if production bot running, don't reply in testing channel
    # if testing bot, don't reply in regular bot channel
    if message.channel.id == CHANNEL_ID_DONT_RESPOND:
        return
    
    await Command.execute(neighbor, context);
    await Uncontested.execute(context);
            
@client.event
async def on_raw_reaction_add(reaction):
    
    # if production bot running, don't reply in testing channel
    # if testing bot, don't reply in regular bot channel
    if reaction.channel_id == CHANNEL_ID_DONT_RESPOND:
        return
    
    if reaction.member is None or reaction.member.bot:
        return;
    if not reaction.event_type == "REACTION_ADD":
        return;
    if RUN_AUTO_COMMANDS and reaction_roles_enabled():
        from commands.reaction_roles import reaction_roles
        if await reaction_roles.on_reaction(reaction):
            return
    context = Context();
    context.type = "REACTION";
    context.guild = client.get_guild(reaction.guild_id);
    if context.guild is None:
        return
    try:
        context.channel = await context.guild.fetch_channel(reaction.channel_id)
        context.message = await context.channel.fetch_message(reaction.message_id)
    except discord.NotFound:
        # A second reaction can arrive just after staff removed the queue card.
        return
    from commands.council_instruction_achievements import coordinator, is_check, rank_of
    if RUN_AUTO_COMMANDS and is_check(reaction.emoji):
        if context.guild.id == FF.guild and rank_of(context.channel) is not None:
            coordinator.request(context.guild, commands.set_nick)
    context.author = context.message.author;
    context.user = reaction.member;
    context.ID_bundle = FF if context.guild.id == FF.guild else PHOENIX;
    context.emoji = reaction.emoji;
    context.author_id = context.message.author.id;
    context.author_role_ids = [role.id for role in context.message.author.roles];
    context.reaction = reaction;
    context.set_access_type();

    await Uncontested.execute(context);
    
@client.event
async def on_raw_reaction_remove(reaction):
    if reaction.channel_id == CHANNEL_ID_DONT_RESPOND:
        return
    from commands.council_instruction_achievements import is_check
    if RUN_AUTO_COMMANDS and is_check(reaction.emoji):
        _refresh_council_instructions(reaction)
    from ticket_flow import on_assignment_removed
    await on_assignment_removed(client, reaction, FF)


def _refresh_council_instructions(payload):
    if not RUN_AUTO_COMMANDS or payload.channel_id == CHANNEL_ID_DONT_RESPOND:
        return
    from commands.council_instruction_achievements import coordinator
    guild = client.get_guild(payload.guild_id)
    if coordinator.relevant_channel(guild, payload.channel_id):
        coordinator.request(guild, commands.set_nick)


@client.event
async def on_raw_reaction_clear(payload):
    _refresh_council_instructions(payload)


@client.event
async def on_raw_reaction_clear_emoji(payload):
    from commands.council_instruction_achievements import is_check
    if is_check(payload.emoji):
        _refresh_council_instructions(payload)


@client.event
async def on_user_update(before, after):
    if not after.bot:
        get_rolodex().user_updated(before, after)


@client.event
async def on_member_update(before, after):
    get_rolodex().member_updated(before, after)
    if after.bot:
        return 0;
    
    if after.display_name != before.display_name:
        await commands.set_nick(after, after.guild, True);
        
    if after.guild.id == 647883751853916162:
        # await commands.assign_family(client, before, after);
        
        current_date = datetime.date.today()
        target_date = datetime.date(current_date.year, 10, 2)
        
        
        before_role_ids = [x.id for x in before.roles];
        after_role_ids = [x.id for x in after.roles];
        NH_roles = {
            FF.p_neighbors_role : "ffp",
            FF.neighbors_role : "ff",
            FF.j_neighbors_role : "ffj",
            1334660124639236267: "ffj2",
            FF.g_neighbors_role : "ffg", 
            1342329111359656008: "ffc", 
            FF.r_neighbors_role : "ffr"}
        joinlist = await after.guild.fetch_channel(943263445724311572);
        leavelist = await after.guild.fetch_channel(1138557740185305169)

        before_nh_roles = set(before_role_ids) & set(NH_roles.keys())
        after_nh_roles = set(after_role_ids) & set(NH_roles.keys())
        for role_id in sorted(after_nh_roles - before_nh_roles):
            NH = NH_roles[role_id];
            await joinlist.send(f"{after.display_name} ({after.mention}) has joined {NH}")
            
        for role_id in sorted(before_nh_roles - after_nh_roles):
            NH = NH_roles[role_id];
            await leavelist.send(f"{after.display_name} ({after.mention}) has left {NH}")
            
        if len(after_nh_roles) > 0:
            await after.add_roles(after.guild.get_role(1181330910747054211));
        else:
            await after.remove_roles(after.guild.get_role(1181330910747054211))
            
        
            
            
        
        # rp_channel = await after.guild.fetch_channel(1156989701518020609);
        
        # if bool(set(role_ids) & set(neighbor_roles)) and not bool(set(role_ids) & set(family_roles)):
        #     await rp_channel.send(f"It seems like <@{after.id}> has a Neighbor role, but no Family role! That doesn't seem right 🤨");
        # if not bool(set(role_ids) & set(neighbor_roles)) and bool(set(role_ids) & set(family_roles)):
        #     await rp_channel.send(f"It seems like <@{after.id}> has a family role, but no Family role! I don't think it works like that 🫠");
        
        # role = discord.utils.get(after.guild.roles, id=1024052938752151552)
        # count = sum(1 for member in after.guild.members if role in member.roles)
        # if count > 30:
        #     await rp_channel.send(f"Wow! There are {count} members with the Pro Neighbor role! I didn't know that was possible! 😀")
        
        # role = discord.utils.get(after.guild.roles, id=656112994392080384)
        # count = sum(1 for member in after.guild.members if role in member.roles)
        # if count > 30:
        #     await rp_channel.send(f"Wow! There are {count} members with the Main Neighbor role! That's... cool... 🥹")
            
        # role = discord.utils.get(after.guild.roles, id=689928709683150909)
        # count = sum(1 for member in after.guild.members if role in member.roles)
        # if count > 30:
        #     await rp_channel.send(f"Wow! There are {count} members with the Junior Neighbor role! How'd you manage that? 🤨")
            
        # role = discord.utils.get(after.guild.roles, id=1034248720058945577)
        # count = sum(1 for member in after.guild.members if role in member.roles)
        # if count > 30:
        #     await rp_channel.send(f"Wow! There are {count} members with the Resort Neighbor role! Maybe fix it? 😗")
            
        # role = discord.utils.get(after.guild.roles, id=1173325157767589988)
        # count = sum(1 for member in after.guild.members if role in member.roles)
        # if count > 30:
        #     await rp_channel.send(f"Wow! There are {count} members with the Garden Neighbor role! Who let that happen? Wasn't me 😊")

    
@client.event
async def on_member_join(member, NH = None):
    get_rolodex().observe_member(member, source="gateway")
    if (member.guild.id != 647883751853916162):
        return 0;
    
    if NH is None:
        guild = client.get_guild(FF.guild);
        general = await guild.fetch_channel(FF.general_channel); 
        target = await general.send(f"**Welcome to Town, <@{str(member.id)}>!\nWe're happy to see you.**\n\nIf you're looking for a Neighborhood, please let us know! You can learn more about us here: <#648257841064574986>");
        with open("welcome_town.png", 'rb') as file:
            await general.send(file=discord.File(file))
        await general.send("<@&1550347140503568465> we have a visitor! 🥳")
   
   
@client.event
async def on_member_remove(member):
    get_rolodex().member_left(member)
    if (member.guild.id != 647883751853916162):
        return 0;
    
    guild = client.get_guild(FF.guild);
    general = await guild.fetch_channel(FF.general_channel);  
    await general.send(member.name + " has left Town."); 
    with open("leaving_town.png", 'rb') as file:
            await general.send(file=discord.File(file))

@client.event
async def on_message_edit(before, after):
    if (after.guild.id != 647883751853916162):
        try:
            audit = await after.guild.fetch_channel(PHOENIX.audit_channel);
        except Exception as e:
            pass;
    else:
        audit = await after.guild.fetch_channel(FF.audit_channel);
    
    if after.author.bot:
        return 0;

    # context = Context(before = before, after = after, message = after);

    # similarity = difflib.SequenceMatcher(None, context.before.content, context.after.content).ratio();
    # if similarity < .75:
    #     audit_channel = await context.guild.fetch_channel(736279745150320688);
    #     before_content = convert_mentions_to_text(context, context.before.content);
    #     after_content = convert_mentions_to_text(context, context.after.content)
    #     text = f"*A message from <@{context.author_id}> ({context.author}) was edited:*\n> {before_content}\n\n> {after_content}";
    #     await audit_channel.send(text);

    matcher = difflib.SequenceMatcher(None, before.content, after.content)

    # Get the percentage of similarity between the strings
    similarity = matcher.ratio()

    flag = False;
    if (similarity < .95):
        flag = True;

    if flag:
        await audit.send(f"{before.author} edited a message.");
        await audit.send(f"{before.content}");
        await audit.send(f"{after.content}");

@client.event
async def on_message_delete(message):
    try:
        audit = await message.guild.fetch_channel(FF.audit_channel);

        await audit.send(f"A message from {message.author} was deleted.");
        await audit.send(f"{message.content}");
    except:
        print("Error with delete!");
    
@client.event
async def on_raw_message_edit(payload):
    from commands.reaction_roles import reaction_roles
    reaction_roles.invalidate(payload.guild_id, payload.channel_id)


@client.event
async def on_raw_message_delete(payload):
    from commands.reaction_roles import reaction_roles
    reaction_roles.invalidate(payload.guild_id, payload.channel_id)
    _refresh_council_instructions(payload)


@client.event
async def on_raw_bulk_message_delete(payload):
    from commands.reaction_roles import reaction_roles
    reaction_roles.invalidate(payload.guild_id, payload.channel_id)
    _refresh_council_instructions(payload)


def reaction_roles_enabled():
    from commands.reaction_roles import CONFIG_CHANNEL_ID, PANEL_CHANNEL_ID
    return CHANNEL_ID_DONT_RESPOND not in (CONFIG_CHANNEL_ID, PANEL_CHANNEL_ID)


@tasks.loop(minutes=15)
async def repair_reaction_roles():
    if RUN_AUTO_COMMANDS and reaction_roles_enabled():
        from commands.reaction_roles import run_repair
        await run_repair(client)


@tasks.loop(minutes=5)
async def council_calendar_announcements():
    if RUN_AUTO_COMMANDS:
        from commands.council_calendar_announcements import run
        await run(client)


@tasks.loop(minutes=1)
async def manage_scheduled_commands():
    print("scheduler")
    if not RUN_AUTO_COMMANDS:
        return;
    await Scheduled.execute(client)
    from commands.hk_reminders import run_hk_reminders
    await run_hk_reminders(client)
    from commands.personal_reminders import run_personal_reminders
    await run_personal_reminders(client)

@tasks.loop(minutes=5)
async def manage_timed_commands():
    print("here");
    if not RUN_AUTO_COMMANDS:
        return;
    await Loop.execute(client);
    from ticket_reminders import run
    await run(client, FF)

import os
from pathlib import Path
from dotenv import load_dotenv

# Always load .env from the same directory as this file
load_dotenv(Path(__file__).resolve().parent / ".env")
BOT_TOKEN = os.environ["BOT_TOKEN"] 
CHANNEL_ID_DONT_RESPOND = int(os.environ["CHANNEL_ID_DONT_RESPOND"])
print(f"Don't respond to: {CHANNEL_ID_DONT_RESPOND}")
client.run(BOT_TOKEN, reconnect=True);
