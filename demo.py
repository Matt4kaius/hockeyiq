"""Launch a fresh, loopback-only HockeyIQ demo with fictional data."""
from datetime import date, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import accounts

EMAIL = 'demo@hockeyiq.test'


def sample_data():
    today = date.today()
    weekend = {'id': 'winter-classic', 'name': 'Winter Classic', 'date': str(today + timedelta(days=4)), 'type': 'Tournament'}
    players = [
        {'name': name, 'number': number, 'position': position}
        for name, number, position in [
            ('Riley Morgan', 9, 'Forward'), ('Casey Parker', 17, 'Defense'),
            ('Jordan Ellis', 31, 'Goalie'), ('Avery Quinn', 11, 'Forward'),
            ('Taylor Reed', 22, 'Defense'), ('Cameron Blake', 14, 'Forward'),
        ]
    ]
    events = [
        {'id': f'event-{i}', 'type': kind, 'period': period, 'clock': clock,
         'player': player, 'assist': assist, 'assist2': '', 'strength': strength,
         'line': line, 'detail': detail}
        for i, (kind, period, clock, player, assist, strength, line, detail) in enumerate([
            ('Shift', 1, '12:00', '', '', 'Power play', '9 / 11 / 14', 'First power-play unit'),
            ('Goal for', 1, '11:24', '9', '11', 'Power play', '', 'Wrist shot from the slot'),
            ('Shift', 1, '11:24', '', '', 'Even strength', '9 / 11 / 14', ''),
            ('Save', 1, '08:14', '31', '', 'Even strength', '', 'Glove save'),
            ('Goal against', 2, '09:32', '31', '', 'Even strength', '', ''),
            ('Save', 2, '04:11', '31', '', 'Even strength', '', 'Stopped a breakaway'),
            ('Goal for', 3, '07:05', '14', '9', 'Even strength', '', 'Rebound'),
            ('Faceoff win', 3, '03:42', '9', '', 'Even strength', '', 'Defensive zone'),
        ], 1)
    ]
    completed = {'id': 'completed-game', 'opponent': 'Lake City Lakers', 'date': str(today - timedelta(days=2)),
                 'rink': 'North Arena', 'weekend': '', 'status': 'Final', 'events': events,
                 'official': {'gf': 2, 'ga': 1, 'pp': 1, 'pk': 0, 'verified': True}}
    upcoming = {'id': 'upcoming-game', 'opponent': 'West Metro Wolves', 'date': weekend['date'],
                'rink': 'North Arena', 'weekend': weekend['id'], 'status': 'Scheduled', 'events': []}
    return {'teams': [
        {'id': 'north-stars', 'name': 'North Stars 14U', 'players': players,
         'games': [completed, upcoming], 'weekends': [weekend]},
        {'id': 'ice-hawks', 'name': 'Ice Hawks 12U', 'players': [
            {'name': 'Sam Rivera', 'number': 8, 'position': 'Forward'},
            {'name': 'Drew Bell', 'number': 30, 'position': 'Goalie'},
        ], 'games': [], 'weekends': []},
    ]}


def main():
    with TemporaryDirectory(prefix='hockeyiq-demo-') as directory:
        database = Path(directory) / 'demo.sqlite3'
        os.environ['HOCKEYIQ_DB'] = str(database)
        os.environ['HOCKEYIQ_ORIGIN'] = 'http://127.0.0.1:8765'
        os.environ['HOCKEYIQ_DEV_OCR'] = '1'
        for key in ('STRIPE_RESTRICTED_KEY', 'STRIPE_PRICE_ID', 'STRIPE_WEBHOOK_SECRET'):
            os.environ.pop(key, None)
        from server import LocalServer, application, make_server

        accounts.setup(database)
        with accounts.database(database, True) as db:
            password = accounts.token()
            code = accounts.create_org(db, 'HockeyIQ Demo League', EMAIL, password, sample_data())
            _, session, _ = accounts.authenticate(db, {
                'email': EMAIL, 'password': password, 'code': code, 'label': 'Local demo',
            }, {}, 4)
            db.execute('UPDATE sessions SET expires=? WHERE hash=?',
                       (accounts.now() + 365 * 86400, accounts.digest(session)))

        def demo_app(env, start_response):
            # The demo listens only on loopback and uses a disposable database.
            # Supply the demo session to the app without exposing its credential to the browser.
            def respond(status, headers):
                if env['PATH_INFO'] == '/' and status == '200 OK':
                    headers = [(name, value) for name, value in headers if name.lower() != 'content-length']
                return start_response(status, headers)

            result = application({**env, 'HTTP_COOKIE': f'hq_session={session}'}, respond)
            if env['PATH_INFO'] == '/' and env['REQUEST_METHOD'] == 'GET':
                return [part.replace(b'</head>', b'<style>[data-action="signout"]{display:none}</style></head>') for part in result]
            return result

        with make_server('127.0.0.1', 8765, demo_app, server_class=LocalServer) as server:
            print('HockeyIQ demo: http://127.0.0.1:8765/', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == '__main__':
    main()
