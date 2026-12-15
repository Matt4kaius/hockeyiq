"""Extract score-sheet text for human review without altering game stats."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from accounts import Problem
from domain import attachment

def run(args, directory):
    try:
        return subprocess.run(args, cwd=directory, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=18).stdout.decode(errors='replace')
    except (subprocess.SubprocessError, OSError) as error:
        raise Problem(422, 'Could not read this score sheet. Try a clearer image or enter the transcription.') from error


def transcribe(url):
    mime, content = attachment(url)
    tess = shutil.which('tesseract')
    if not tess:
        raise Problem(503, 'OCR requires Tesseract on the server.')
    with TemporaryDirectory(prefix='hockeyiq-ocr-') as tmp:
        directory = Path(tmp)
        if mime == 'application/pdf':
            render = shutil.which('pdftoppm')
            if not render:
                raise Problem(503, 'PDF OCR requires Poppler on the server.')
            source = directory / 'sheet.pdf'
            source.write_bytes(content)
            run([render,'-png','-f','1','-l','6','-scale-to','2200',str(source),str(directory/'page')], tmp)
            inputs = sorted(directory.glob('page-*.png'), key=lambda p:int(p.stem.split('-')[-1]))
        else:
            source = directory / ('sheet.' + mime.split('/')[1])
            source.write_bytes(content)
            inputs = [source]
        texts = []
        for image in inputs:
            texts.append(run([tess,str(image),'stdout','-l','eng'],tmp).strip())
    result = '\n\n'.join(texts).strip()[:20000]
    if not result:
        raise Problem(422, 'No readable text found. Enter a transcription or try a clearer image.')
    return result
