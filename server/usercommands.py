"""
The user's own commands: snippets the app's Commands sheet types into the
Terminal ("Your commands").

They live on the Mac, in ~/.config/lemon/commands.json, so every paired phone
shows the same list and `lemon command add` can fill it from a script. Each is

  {"id": ..., "name": "Deploy", "text": "npm run deploy", "run": true}

`run` false means the text is typed and left on the prompt for the user to
finish; true presses Return after it. The order of the list is the order the
app shows. Nothing here ever runs a command: the phone types the text into
its own terminal, exactly as if the owner had typed it.
"""
import os

from common import CONFIG_DIR, ID_PATTERN, file_lock, new_id, read_json, write_json

COMMANDS_FILE = os.path.join(CONFIG_DIR, 'commands.json')
MAX_COMMANDS = 100
MAX_NAME_CHARS = 40
MAX_TEXT_CHARS = 2000
# A snippet may span lines and hold tabs; no other control character is ever typed for the user
ALLOWED_CONTROLS = '\n\t'
NO_SUCH_COMMAND = 'no such command'


class CommandError(Exception):
    """A refusal with a fixed phrase, safe to show on the phone or the CLI."""


def clean_name(name):
    """One short printable line."""
    printable = ''.join(ch for ch in str(name or '') if ch.isprintable())
    cleaned = ' '.join(printable.split())
    if not cleaned:
        raise CommandError('give the command a name')
    if len(cleaned) > MAX_NAME_CHARS:
        raise CommandError(f'the name is longer than {MAX_NAME_CHARS} characters')
    return cleaned


def clean_text(text):
    """What gets typed: printable text, new lines and tabs."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    cleaned = ''.join(ch for ch in text if ch.isprintable() or ch in ALLOWED_CONTROLS).strip('\n')
    if not cleaned.strip():
        raise CommandError('the command is empty')
    if len(cleaned) > MAX_TEXT_CHARS:
        raise CommandError(f'the command is longer than {MAX_TEXT_CHARS} characters')
    return cleaned


def load():
    """Every saved command, in the user's order. Anything malformed in the file is left out."""
    saved = read_json(COMMANDS_FILE, [])
    if not isinstance(saved, list):
        return []
    return [
        {'id': item['id'], 'name': item['name'], 'text': item['text'], 'run': bool(item.get('run', True))}
        for item in saved
        if isinstance(item, dict) and ID_PATTERN.match(str(item.get('id', ''))) and isinstance(item.get('name'), str) and isinstance(item.get('text'), str)
    ]


def find(commands, key):
    """The command with this id, or else this name (the CLI takes either)."""
    by_id = [item for item in commands if item['id'] == key]
    matches = by_id or [item for item in commands if item['name'].lower() == str(key).lower()]
    if not matches:
        raise CommandError(NO_SUCH_COMMAND)
    return matches[0]


def add(name, text, should_run=True):
    with file_lock(COMMANDS_FILE):
        commands = load()
        if len(commands) >= MAX_COMMANDS:
            raise CommandError(f'that is the limit: {MAX_COMMANDS} commands')
        command = {'id': new_id(), 'name': clean_name(name), 'text': clean_text(text), 'run': bool(should_run)}
        write_json(COMMANDS_FILE, commands + [command])
        return command


def update(command_id, name, text, should_run):
    with file_lock(COMMANDS_FILE):
        commands = load()
        command = find(commands, command_id)
        command.update(name=clean_name(name), text=clean_text(text), run=bool(should_run))
        write_json(COMMANDS_FILE, commands)
        return command


def remove(key):
    """Forget one command, by id or by name; returns it."""
    with file_lock(COMMANDS_FILE):
        commands = load()
        command = find(commands, key)
        write_json(COMMANDS_FILE, [item for item in commands if item['id'] != command['id']])
        return command


def reorder(ids):
    """Put the commands in this order of ids; any id left out keeps its place after them."""
    if not isinstance(ids, list):
        raise CommandError('the order must be a list of ids')
    with file_lock(COMMANDS_FILE):
        commands = load()
        by_id = {item['id']: item for item in commands}
        wanted = [by_id[i] for i in dict.fromkeys(str(i) for i in ids) if i in by_id]
        rest = [item for item in commands if item not in wanted]
        write_json(COMMANDS_FILE, wanted + rest)
        return wanted + rest
