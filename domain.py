"""Validate organization workspace changes before committing them."""
import base64
import binascii
import re
from datetime import date
from accounts import Problem

EVENT_TYPES = ('Goal for','Goal against','Shot for','Shot against','Save','Faceoff win','Faceoff loss','Penalty','Shift','Note')
STRENGTHS = ('Even strength','Power play','5-on-3','Penalty kill','3-on-5')
MIME = {'image/png': b'\x89PNG\r\n\x1a\n', 'image/jpeg': b'\xff\xd8\xff', 'image/webp': b'RIFF', 'application/pdf': b'%PDF-'}


def require(ok):
    if not ok:
        raise Problem(400, 'Invalid team or game data.')


def string(value, limit, required=False):
    require(isinstance(value, str) and len(value) <= limit and (not required or value.strip()))


def integer(value, low, high):
    require(type(value) is int and low <= value <= high)


def id_field(value):
    require(isinstance(value, str) and re.fullmatch(r'[\w-]{1,80}', value, re.ASCII))


def valid_date(value):
    string(value, 10, True)
    require(date.fromisoformat(value).isoformat() == value)


def records(items, limit, key='id'):
    require(isinstance(items, list) and len(items) <= limit)
    mapped = {item[key]: item for item in items}
    require(len(mapped) == len(items))
    return mapped


def attachment(url):
    string(url, 7_000_000, True)
    prefix, separator, encoded = url.partition(',')
    mime = prefix.removeprefix('data:').removesuffix(';base64')
    require(separator and mime in MIME and prefix == f'data:{mime};base64')
    raw = base64.b64decode(encoded, validate=True)
    require(len(raw) <= 5_000_000 and raw.startswith(MIME[mime]))
    if mime == 'image/webp':
        require(raw[8:12] == b'WEBP')
    return mime, raw


def visible_workspace(workspace, role):
    if role in ('scorekeeper', 'viewer'):
        for team in workspace['teams']:
            for game in team['games']:
                game['events'] = [event for event in game['events'] if event['type'] != 'Note']
    return workspace


def restore_hidden_notes(old, new, role):
    if role != 'scorekeeper':
        return
    known = {(team['id'], game['id']): game['events'] for team in old['teams'] for game in team['games']}
    for team in new['teams']:
        for game in team['games']:
            entries = records(game['events'], 2000)
            prior = known.get((team['id'],game['id']),[])
            notes = {event['id']: event for event in prior if event['type']=='Note'}
            if notes.keys() & entries.keys():
                raise Problem(403, 'Coaching notes require a coaching role.')
            by_id = {**entries, **notes}
            ordered = [by_id.pop(event['id']) for event in prior if event['id'] in by_id]
            game['events'] = ordered + list(by_id.values())


def validate(old, new, role, actor, timestamp):
    try:
        return validate_workspace(old, new, role, actor, timestamp)
    except (TypeError, ValueError, KeyError, AttributeError, binascii.Error) as error:
        raise Problem(400, 'Invalid team or game data.') from error


def validate_workspace(old, new, role, actor, timestamp):
    old_teams = records(old['teams'], 100)
    teams = records(new['teams'], 100)
    require(set(new) == {'teams'} and old_teams.keys() <= teams.keys())
    if role in ('scorekeeper', 'coach') and old_teams.keys() != teams.keys():
        raise Problem(403, 'Only organizers and owners can add teams.')
    for team_id, team in teams.items():
        require(set(team) == {'id','name','players','games','weekends'})
        id_field(team_id)
        string(team['name'], 80, True)
        before = old_teams.get(team_id, {'players': [], 'weekends': [], 'games': []})
        if role in ('scorekeeper', 'coach') and any(team[k] != before[k] for k in ('name','players','weekends') if k in before):
            raise Problem(403, 'Only organizers and owners can update team setup.')
        players = records(team['players'], 100, 'number')
        for number, player in players.items():
            integer(number, 0, 99)
            string(player['name'], 100, True)
            require(player['position'] in ('Forward','Defense','Goalie'))
        weekends = records(team['weekends'], 1000)
        require(records(before['weekends'], 1000).keys() <= weekends.keys())
        for key, weekend in weekends.items():
            id_field(key)
            string(weekend['name'], 100, True)
            valid_date(weekend['date'])
            require(weekend['type'] in ('Tournament','Friendly weekend'))
        prior_games = records(before['games'], 3000)
        games = records(team['games'], 3000)
        require(prior_games.keys() <= games.keys())
        for game_id, game in games.items():
            id_field(game_id)
            require(set(game) <= {'id','opponent','date','rink','weekend','status','events','sources','official','officialHistory'})
            prior = prior_games.get(game_id, {})
            if game == prior:
                continue
            if role in ('scorekeeper', 'coach') and (not prior or any(game[k] != prior.get(k) for k in ('date','opponent','rink','weekend'))):
                raise Problem(403, 'Only organizers and owners can schedule games.')
            string(game['opponent'], 100, True)
            string(game['rink'], 100)
            valid_date(game['date'])
            require(game['status'] in ('Scheduled','In progress','Final'))
            require(game['weekend'] == '' or game['weekend'] in weekends)
            old_events = records(prior.get('events', []), 2000)
            events = records(game['events'], 2000)
            require(old_events.keys() <= events.keys())
            for event_id, event in events.items():
                id_field(event_id)
                require(set(event) <= {'id','period','clock','type','player','assist','assist2','strength','line','detail','author'})
                previous = old_events.get(event_id, {})
                if event == previous:
                    continue
                require(event['type'] in EVENT_TYPES and event['strength'] in STRENGTHS)
                integer(event['period'], 1, 20)
                require(re.fullmatch(r'[0-9]{2}:[0-5][0-9]', event['clock']))
                string(event.get('line',''), 100)
                string(event.get('detail',''), 300)
                for key in ('player','assist','assist2'):
                    number = event.get(key,'')
                    require(number == '' or isinstance(number,str) and number.isdecimal() and int(number) in players)
                involved = [event[k] for k in ('player','assist','assist2') if event.get(k,'')]
                if event['type'] == 'Goal for':
                    require(len(set(involved)) == len(involved))
                else:
                    require(not event.get('assist') and not event.get('assist2'))
                if event['type'] == 'Note' or previous.get('type') == 'Note':
                    if role == 'scorekeeper' or (previous.get('author') and previous['author'] != actor and role not in ('owner','organizer')):
                        raise Problem(403, 'You cannot change this coaching note.')
                    require(event['type'] == 'Note')
                    event['author'] = previous.get('author') or actor
            previous_sources = prior.get('sources', [])
            sources = game.get('sources', [])
            require(isinstance(sources,list) and len(sources) <= 30 and sources[:len(previous_sources)] == previous_sources)
            for source in sources[len(previous_sources):]:
                require(set(source) <= {'name','url','text','addedAt','addedBy'})
                string(source['name'], 255, True)
                attachment(source['url'])
                string(source['text'], 20000)
                source['addedAt'] = timestamp
                source['addedBy'] = actor
            official = game.get('official')
            old_official = prior.get('official')
            require(official is not None or old_official is None)
            history = prior.get('officialHistory', [])
            if official is not None:
                require(set(official) <= {'gf','ga','pp','pk','verified'})
                for field in ('gf','ga','pp','pk'):
                    if field in official or (official != old_official and official.get('verified')):
                        integer(official[field], 0, 250)
                require(type(official.get('verified',False)) is bool)
                if game['events'] != prior.get('events', []):
                    if old_official is None:
                        raise Problem(400, 'Save game events before verifying totals.')
                    official = {**old_official, 'verified': False}
                    game['official'] = official
                elif official != old_official or game.get('officialHistory') != prior.get('officialHistory'):
                    history = [*history, {'previous': old_official,'by': actor,'at':timestamp}]
            if history or 'officialHistory' in game:
                game['officialHistory'] = history
    return new
