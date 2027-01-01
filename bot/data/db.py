import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from functools import wraps
from os import getenv
from typing import List
from typing import Optional, Callable, Awaitable

from asyncpg import create_pool, Connection, Pool
from telegram import Message
import os

from data.lang import GERMAN
from data.model import Post, ANIMATION, VIDEO, PHOTO
from settings.config import DATABASE_URL_NN, DATABASE_URL


class DBPool:
    _pool: Optional[Pool] = None
    _lock: Optional[asyncio.Lock] = None

    @classmethod
    def is_test(cls) -> bool:
        return 'pytest' in sys.modules or getenv('TESTING') == 'true'

    @classmethod
    async def get_pool(cls) -> Optional[Pool]:
        if cls.is_test():
            return None
        if cls._pool is None:
            if cls._lock is None:
                cls._lock = asyncio.Lock()
            async with cls._lock:
                if cls._pool is None:
                    cls._pool = await create_pool(
                        DATABASE_URL,
                        min_size=2,
                        max_size=5,
                        max_inactive_connection_lifetime=300,
                        server_settings={"application_name": "ptb-mn"},
                    )
        return cls._pool

    @classmethod
    @asynccontextmanager
    async def connection(cls):
        if cls.is_test():
            yield None
            return

        pool = await cls.get_pool()
        async with pool.acquire() as conn:
            yield conn


def db(func: Callable[..., Awaitable]):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        if DBPool.is_test():
            return await func(*args, **kwargs)
        if kwargs.get("conn") is not None:
            return await func(*args, **kwargs)
        async with DBPool.connection() as conn:
            kwargs["conn"] = conn
            return await func(*args, **kwargs)

    return wrapper


@db
async def get_mg(meg_id: str, conn: Connection = None):
    res = await conn.fetchrow("select * from posts p where p.media_group_id=$1 and p.lang='de'", meg_id)
    logging.debug(f">>> get_mg: {res}")
    return res


@db
async def query_files(meg_id: str, conn: Connection) -> List[Post]:
    rows = await conn.fetch("select * from posts p where p.media_group_id=$1 and p.lang='de'", meg_id)
    logging.debug(f">>> query_files: {rows}")
    return [Post(**row) for row in rows]


@db
async def query_replies(msg_id: int, lang_key: str, conn: Connection) -> Optional[int]:
    """The message id to reply to in *lang_key*: the language counterpart of the
    post the German message replied to (same lookup as query_replies4).
    """
    res = await conn.fetchrow(
        "select p.msg_id from posts p where p.lang=$1 and p.post_id = "
        "(select pp.post_id from posts pp where pp.msg_id=$2 and pp.lang='de')",
        lang_key, msg_id)
    logging.debug(f">>> query_replies: {res}")
    return res[0] if res is not None else None


@db
async def query_replies2(post_id: int, lang_key: str, conn: Connection = None):
    res = await conn.fetchrow("select p.reply_id from posts p where p.post_id=$1 and p.lang=$2",
                              post_id, lang_key)

    logging.debug(f">>> query_replies2: {res}")
    return res


@db
async def get_post_id(msg: Message, conn: Connection = None):
    if msg.reply_to_message is None:
        return

    res = await conn.fetchrow("select p.post_id from posts p where p.msg_id=$1 and p.lang='de'",
                              msg.reply_to_message.id)

    logging.debug(f">>> get_post_id: {res}")
    return res[0] if res is not None else res


@db
async def get_post_id2(msg_id: int, conn: Connection = None):
    res = await conn.fetchrow("select p.post_id from posts p where p.msg_id=$1 and p.lang='de'", msg_id)

    return res[0] if res is not None else res


@db
async def query_replies3(post_id: int, lang_key: str, conn: Connection = None):
    res = await conn.fetchrow("select p.reply_id from posts p where p.post_id=$1 and p.lang=$2",
                              post_id, lang_key)

    logging.debug(f">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> {res}")
    return res[0] if res is not None else res


@db
async def query_replies4(msg: Message, lang_key: str, conn: Connection = None):
    if msg.reply_to_message is None:
        return

    res = await conn.fetchrow(
        "select p.msg_id from posts p where p.lang=$1 and p.post_id = (select pp.post_id from posts pp where pp.msg_id = $2 and pp.lang='de')",
        lang_key, msg.reply_to_message.id)

    logging.debug(f">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> {res}")
    return res[0] if res is not None else res


@db
async def get_msg_id(msg_id: int, lang_key: str, conn: Connection = None):
    res = await conn.fetchrow(
        "select p.msg_id from posts p where p.lang=$1 and p.post_id = (select pp.post_id from posts pp where pp.msg_id = $2 and pp.lang='de')",
        lang_key, msg_id)
    logging.debug(f">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> {res}")
    return res[0] if res is not None else res


@db
async def get_lang_msg_id_for_de_msg_id(de_msg_id: int, lang_key: str, conn: Connection = None) -> Optional[int]:
    """Given a DE channel message ID, return the corresponding message ID in the target language channel.

    Used to rewrite t.me/<german_username>/<de_msg_id> links in translated posts so they point
    to the equivalent message in the destination language channel.
    Returns None if no mapping exists (caller should keep the original link).
    """
    if conn is None:
        return None
    res = await conn.fetchval(
        "select p.msg_id from posts p "
        "where p.lang=$1 and p.post_id = ("
        "  select pp.post_id from posts pp where pp.msg_id=$2 and pp.lang='de'"
        ")",
        lang_key, de_msg_id)
    return res


@db
async def get_media_group_msg_ids(media_group_id: str, lang_key: str, conn: Connection = None) -> List[int]:
    """Return all msg_ids for a given media group in the specified language, ordered by msg_id."""
    rows = await conn.fetch(
        "select p.msg_id from posts p "
        "where p.lang=$1 and p.post_id in "
        "(select pp.post_id from posts pp where pp.media_group_id=$2 and pp.lang='de') "
        "order by p.msg_id",
        lang_key, media_group_id)
    logging.debug(f">>> get_media_group_msg_ids: {rows}")
    return [row[0] for row in rows]


@db
async def get_file_id(msg_id: int, conn: Connection = None):
    res = await conn.fetchrow("select p.file_id from posts p where p.msg_id=$1", msg_id)

    logging.debug(f">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> {res}")
    return res[0] if res is not None else res


@db
async def update_text(msg_id: int, text: str, lang_key: str = GERMAN.lang_key, conn: Connection = None):
    await conn.execute("update posts p set text=$1 where p.msg_id=$2 and p.lang=$3",
                       text, msg_id, lang_key)


@db
async def update_post(msg: Message, lang_key: str = GERMAN.lang_key, conn: Connection = None):
    if len(msg.photo) != 0:
        file_type = PHOTO
        file_id = msg.photo[-1].file_id
    elif msg.video is not None:
        file_type = VIDEO
        file_id = msg.video.file_id
    elif msg.animation is not None:
        file_type = ANIMATION
        file_id = msg.animation.file_id
    else:
        file_type = None
        file_id = None

    if msg.caption is not None:
        text = msg.caption_html_urled
    elif msg.text is not None:
        text = msg.text_html_urled
    else:
        text = None

    await conn.execute(
        "update posts p set file_id=$1, text=$2, file_type=$3 where p.msg_id=$4 and p.lang=$5",
        file_id, text, file_type, msg.id, lang_key)


@db
async def insert_single3(msg_id: int, reply_id: int, msg: Message, meg_id: str = None,
                         lang_key: str = GERMAN.lang_key,
                         post_id: int = None, conn: Connection = None):  # text=??
    if len(msg.photo) != 0:
        file_type = PHOTO
        file_id = msg.photo[-1].file_id
    elif msg.video is not None:
        file_type = VIDEO
        file_id = msg.video.file_id
    elif msg.animation is not None:
        file_type = ANIMATION
        file_id = msg.animation.file_id
    else:
        file_type = None
        file_id = None
    await insert_single(msg_id=msg_id, meg_id=meg_id, reply_id=reply_id, file_type=file_type, file_id=file_id,
                        lang_key=lang_key, post_id=post_id,
                        spoiler=msg.has_media_spoiler or False
                        )


@db
async def insert_single2(msg: Message, lang_key: str = GERMAN.lang_key, post_id: int = None,
                         conn: Connection = None):
    if len(msg.photo) != 0:
        file_type = PHOTO
        file_id = msg.photo[-1].file_id
    elif msg.video is not None:
        file_type = VIDEO
        file_id = msg.video.file_id
    elif msg.animation is not None:
        file_type = ANIMATION
        file_id = msg.animation.file_id
    else:
        file_type = None
        file_id = None

    reply_id = None if msg.reply_to_message is None else msg.reply_to_message.id

    if msg.caption is not None:
        text = msg.caption_html_urled
    elif msg.text is not None:
        text = msg.text_html_urled
    else:
        text = None

    # add text aswell?
    return await insert_single(msg_id=msg.id, meg_id=msg.media_group_id, reply_id=reply_id, file_type=file_type,
                               file_id=file_id, lang_key=lang_key, post_id=post_id, text=text,
                               spoiler=msg.has_media_spoiler or False)


@db
async def insert_single(msg_id: int, meg_id: str = None, reply_id: int = None, file_type: int = None,
                        file_id: str = None, lang_key: str = GERMAN.lang_key, post_id: int = None, text: str = None,
                        spoiler: bool = False, conn: Connection = None):
    if post_id is None:
        post_id = int(await conn.fetchval("select max(p.post_id) from posts p") or 0) + 1

    res = await conn.fetchval(
        "insert into posts(post_id, msg_id, media_group_id, reply_id, file_type, file_id,lang,text,spoiler) values ($1,$2,$3,$4,$5,$6,$7,$8,$9) returning post_id",
        post_id, msg_id, meg_id, reply_id, file_type, file_id, lang_key, text, spoiler)

    logging.debug(f">> Result: post_id = {res}", )
    return res


@db
async def insert_promo(user_id: int, lang: str, promo_id: int, conn: Connection):
    res = await conn.fetchrow("select * from promos p where p.user_id=$1;", user_id)

    logging.debug(f">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> insert_promo: {res}")
    if res is not None:
        return None

    res = await conn.fetchrow("insert into promos(user_id, lang, promo_id) values ($1,$2,$3) returning user_id;",
                              user_id, lang, promo_id)

    logging.debug(f">> Result: user_id = {res}")
    return res["user_id"]


@db
async def truncate_promo(conn: Connection):
    res = await conn.execute("truncate promos")
    logging.debug(f">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> truncate_promo: {res}")


@db
async def suggest_is_posted(source_channel_id: int, source_message_id: int, conn: Connection = None) -> bool:
    """Return True if this source message has already been forwarded to the suggest channel."""
    res = await conn.fetchval(
        "select 1 from suggest_posts where source_channel_id=$1 and source_message_id=$2",
        source_channel_id, source_message_id)
    return res is not None


@db
async def suggest_insert(source_channel_id: int, source_message_id: int,
                         suggest_message_id: int, text: str = None,
                         conn: Connection = None) -> None:
    """Record a newly forwarded suggest post."""
    await conn.execute(
        "insert into suggest_posts(source_channel_id, source_message_id, suggest_message_id, text) "
        "values ($1,$2,$3,$4) on conflict do nothing",
        source_channel_id, source_message_id, suggest_message_id, text)


@db
async def suggest_get_message_id(source_channel_id: int, source_message_id: int,
                                 conn: Connection = None) -> Optional[int]:
    """Return the suggest channel message ID for a previously forwarded post."""
    res = await conn.fetchval(
        "select suggest_message_id from suggest_posts "
        "where source_channel_id=$1 and source_message_id=$2",
        source_channel_id, source_message_id)
    return res


@db
async def suggest_update_text(source_channel_id: int, source_message_id: int,
                              text: str, conn: Connection = None) -> None:
    """Update the stored text for an already-forwarded suggest post."""
    await conn.execute(
        "update suggest_posts set text=$3 "
        "where source_channel_id=$1 and source_message_id=$2",
        source_channel_id, source_message_id, text)


async def get_suggested_sources() -> List[int]:
    pool_nn = await create_pool(DATABASE_URL_NN)
    async with pool_nn.acquire() as conn:
        res = await conn.fetch("select s.channel_id from sources s where s.is_spread=false;")

    channel_ids = [record["channel_id"] for record in res]
    print(f"SUGGESTED SOURCES: {channel_ids}")
    return channel_ids


@db
async def get_whitelist(conn: Connection = None) -> List[str]:
    rows = await conn.fetch("select link from whitelist order by created_at desc")
    return [row['link'] for row in rows]


@db
async def add_whitelist(link: str, conn: Connection = None):
    await conn.execute("insert into whitelist(link) values ($1) on conflict (link) do nothing", link)


@db
async def remove_whitelist(link: str, conn: Connection = None):
    await conn.execute("delete from whitelist where link=$1", link)


@db
async def get_warnings(user_id: int, chat_id: int, conn: Connection = None) -> int:
    res = await conn.fetchval("select count from warnings where user_id=$1 and chat_id=$2", user_id, chat_id)
    return res if res is not None else 0


@db
async def increment_warnings(user_id: int, chat_id: int, conn: Connection = None) -> int:
    res = await conn.fetchval(
        "insert into warnings(user_id, chat_id, count) values ($1, $2, 1) "
        "on conflict (user_id, chat_id) do update set count = warnings.count + 1, last_warned_at = now() "
        "returning count",
        user_id, chat_id)
    return res


@db
async def decrement_warnings(user_id: int, chat_id: int, conn: Connection = None) -> int:
    res = await conn.fetchval(
        "update warnings set count = greatest(0, count - 1) where user_id=$1 and chat_id=$2 "
        "returning count",
        user_id, chat_id)
    return res if res is not None else 0


@db
async def reset_warnings(user_id: int, chat_id: int, conn: Connection = None):
    await conn.execute("delete from warnings where user_id=$1 and chat_id=$2", user_id, chat_id)


@db
async def update_user_stats(user_id: int, chat_id: int, karma_delta: int = 0, msg_delta: int = 0,
                            conn: Connection = None):
    await conn.execute(
        "insert into user_stats(user_id, chat_id, karma, message_count) values ($1, $2, $3, $4) "
        "on conflict (user_id, chat_id) do update set "
        "karma = user_stats.karma + excluded.karma, "
        "message_count = user_stats.message_count + excluded.message_count",
        user_id, chat_id, karma_delta, msg_delta
    )


@db
async def get_user_stats(user_id: int, chat_id: int, conn: Connection = None):
    return await conn.fetchrow("select * from user_stats where user_id=$1 and chat_id=$2", user_id, chat_id)


@db
async def log_user_event(user_id: int, chat_id: int, event_type: str, conn: Connection = None):
    await conn.execute(
        "insert into user_events(user_id, chat_id, event_type) values ($1, $2, $3)",
        user_id, chat_id, event_type
    )


@db
async def save_message_author(message_id: int, chat_id: int, user_id: int, conn: Connection = None):
    await conn.execute(
        "insert into message_authors(message_id, chat_id, user_id) values ($1, $2, $3) "
        "on conflict (message_id, chat_id) do nothing",
        message_id, chat_id, user_id
    )


@db
async def get_message_author(message_id: int, chat_id: int, conn: Connection = None) -> Optional[int]:
    return await conn.fetchval(
        "select user_id from message_authors where message_id=$1 and chat_id=$2",
        message_id, chat_id
    )


@db
async def handoff_get_pending(conn: Connection = None) -> List[dict]:
    rows = await conn.fetch(
        "select message_id, media_group_id from channel_handoff where processed_at is null order by message_id")
    return [dict(row) for row in rows]


@db
async def handoff_mark_processed(message_id: int, conn: Connection = None) -> None:
    await conn.execute("update channel_handoff set processed_at=now() where message_id=$1", message_id)


@db
async def handoff_enqueue(message_id: int, media_group_id: str = None, conn: Connection = None) -> None:
    """Queue a German channel post for the handoff pipeline (again)."""
    await conn.execute(
        "insert into channel_handoff(message_id, media_group_id) values ($1, $2) "
        "on conflict (message_id) do update set processed_at = null, "
        "media_group_id = excluded.media_group_id",
        message_id, media_group_id)


@db
async def get_post_rows(de_msg_id: int, conn: Connection = None) -> List[Post]:
    """Every stored message of the post whose German message is *de_msg_id*.

    For an album all its German items (and their language copies) belong to the
    same post from an admin's point of view, even though each item has its own
    post_id.
    """
    german = await conn.fetchrow(
        "select post_id, media_group_id from posts where msg_id=$1 and lang='de'", de_msg_id)
    if german is None:
        return []
    if german["media_group_id"]:
        rows = await conn.fetch(
            "select * from posts p where p.post_id in "
            "(select pp.post_id from posts pp where pp.lang='de' and pp.media_group_id=$1)",
            german["media_group_id"])
    else:
        rows = await conn.fetch("select * from posts p where p.post_id=$1", german["post_id"])
    return [Post(**row) for row in rows]


@db
async def delete_post_rows(de_msg_id: int, conn: Connection = None) -> int:
    """Delete the stored rows of the post whose German message is *de_msg_id*."""
    german = await conn.fetchrow(
        "select post_id, media_group_id from posts where msg_id=$1 and lang='de'", de_msg_id)
    if german is None:
        return 0
    if german["media_group_id"]:
        result = await conn.execute(
            "delete from posts where post_id in "
            "(select pp.post_id from posts pp where pp.lang='de' and pp.media_group_id=$1)",
            german["media_group_id"])
    else:
        result = await conn.execute("delete from posts where post_id=$1", german["post_id"])
    return int(result.split()[-1]) if result else 0


@db
async def record_main_post(message_id: int, text: str, posted_at, conn: Connection = None) -> None:
    """Remember a post published to the GERMAN channel - ptb-suggest's topic
    dedup compares against these (a bot cannot read channel history)."""
    await conn.execute(
        "insert into main_posts(message_id, text, posted_at) values ($1, $2, $3) "
        "on conflict (message_id) do update set text = excluded.text",
        message_id, text, posted_at)


async def init_db():
    """Initialize the database schema if tables don't exist."""
    pool = await DBPool.get_pool()
    if pool is None:
        return

    # Embedded schema to avoid path issues in Docker/Quadlet environments
    schema_sql = """
    create table if not exists posts
    (
        post_id        int,
        lang           char(2) not null,
        msg_id         int     not null,
        media_group_id varchar(120),
        reply_id       int,
        file_type      int,
        file_id        varchar(120),
        text           text,
        spoiler boolean default false,
        primary key (msg_id, lang)
    );

    create table if not exists promos
    (
        user_id bigint not null,
        lang char(2),
        promo_id bigint,
        primary key (user_id)
    );

    create table if not exists main_posts
    (
        message_id bigint primary key,
        text       text,
        posted_at  timestamptz not null
    );
    create index if not exists main_posts_posted_at on main_posts (posted_at desc);

    create table if not exists suggest_posts
    (
        source_channel_id  bigint       not null,
        source_message_id  int          not null,
        suggest_message_id int          not null,
        text               text,
        created_at         timestamptz  not null default now(),
        primary key (source_channel_id, source_message_id)
    );

    create table if not exists whitelist
    (
        id serial primary key,
        link text not null unique,
        created_at timestamptz not null default now()
    );

    create table if not exists warnings
    (
        user_id bigint not null,
        chat_id bigint not null,
        count int not null default 0,
        last_warned_at timestamptz not null default now(),
        primary key (user_id, chat_id)
    );

    create table if not exists user_stats
    (
        user_id bigint not null,
        chat_id bigint not null,
        karma int not null default 0,
        message_count int not null default 0,
        joined_at timestamptz not null default now(),
        primary key (user_id, chat_id)
    );

    create table if not exists user_events
    (
        id serial primary key,
        user_id bigint not null,
        chat_id bigint not null,
        event_type varchar(20) not null,
        created_at timestamptz not null default now()
    );

    create table if not exists message_authors
    (
        message_id bigint not null,
        chat_id bigint not null,
        user_id bigint not null,
        created_at timestamptz not null default now(),
        primary key (message_id, chat_id)
    );

    -- GERMAN-channel posts published by other bots (ptb-suggest), which this
    -- bot never receives as updates - see channel/handoff.py.
    create table if not exists channel_handoff
    (
        message_id   int primary key,
        created_at   timestamptz not null default now(),
        processed_at timestamptz
    );
    alter table channel_handoff add column if not exists media_group_id text;
    """

    async with pool.acquire() as conn:
        try:
            await conn.execute(schema_sql)
            logging.info("Database schema initialized successfully.")

            # Seed initial whitelist if empty
            count = await conn.fetchval("select count(*) from whitelist")
            if count == 0:
                initial_links = [
                    "bbc.co.uk", "bbc.com", "bloomberg.com", "businessinsider.com",
                    "cbr.ru", "cnbc.com", "cnn.com", "dw.com", "faz.net", "forbes.com",
                    "icrc.org", "independent.co.uk", "kremlin.ru", "maps.bot.goo.gl",
                    "maps.google.com", "n-tv.de", "ntv.de", "nypost.com", "nytimes.com",
                    "nzz.ch", "reuters.com", "spiegel.de", "statista.com",
                    "t.me/militaernews", "t.me/mnchat", "t.me/sicherheitskonferenz",
                    "tagesschau.de", "theguardian.com", "un.org", "understandingwar.org",
                    "washingtonpost.com", "whitehouse.gov", "wikipedia.org", "wsj.com",
                    "youtu.be", "youtube.com", "zeit.de", "apnews.com"
                ]
                for link in initial_links:
                    await conn.execute("insert into whitelist(link) values ($1) on conflict do nothing", link)
                logging.info("Initial whitelist seeded.")

        except Exception as e:
            logging.error(f"Failed to initialize database schema: {e}")