"""Start the Navig8 viewer at http://127.0.0.1:8765.

  python run.py                            replay the bundled outdoor walk (no hardware needed)
  python run.py --session indoor-distance  replay another recording from recordings/
  python run.py --live                     connect to the device over USB and show the live camera
  python run.py --import                   copy recordings from the device's SD card
"""
import argparse
import json
import os
import sys
import threading
import webbrowser
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--session', default='outdoor-walk', help='folder name in recordings/')
    mode.add_argument('--live', action='store_true')
    mode.add_argument('--import', dest='import_recordings', action='store_true')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()

    use_device = args.live or args.import_recordings
    os.environ['NAVIG8_DEVICE_ENABLED'] = '1' if use_device else '0'
    os.environ['NAVIG8_AUTO_START'] = '1' if args.live else '0'
    url = f'http://127.0.0.1:{args.port}/'
    if args.import_recordings:
        url += '?library=1'
    elif not args.live:
        manifest = ROOT / 'recordings' / args.session / 'manifest.json'
        if not manifest.is_file():
            parser.error(f'recordings/{args.session} does not exist')
        # The outdoor recording begins before the walk starts, so it has a start offset.
        start = json.loads(manifest.read_text()).get('start_s', 0)
        url += f'?session={quote(args.session)}&t={start}'

    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    import uvicorn
    print(f'Navig8: {url}\nPress Ctrl+C to stop.')
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run('bridge.app:app', host='127.0.0.1', port=args.port, log_level='warning')


if __name__ == '__main__':
    main()
