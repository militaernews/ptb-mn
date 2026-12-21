"""/lexikon - look up loaded war-rhetoric terms in the German dictionary."""

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, filters

from util.war_dictionary import format_entry, lookup

USAGE = (
    "Nutzung: /lexikon <Begriff>\n\n"
    "Beispiele: /lexikon СВО · /lexikon Kiewer Regime · /lexikon русня\n"
    "Das Wörterbuch erklärt pro-russische und pro-ukrainische Kriegsrhetorik."
)


async def lexicon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text(USAGE)
        return

    hits = lookup(query)
    if not hits:
        await update.message.reply_text(
            f"Kein Eintrag für „{query}“. Versuche einen kürzeren Begriff oder ein Stichwort."
        )
        return

    await update.message.reply_text("\n\n".join(format_entry(entry) for entry in hits)[:4000])


def register_lexicon(app: Application):
    app.add_handler(CommandHandler("lexikon", lexicon, filters.ChatType.PRIVATE))
