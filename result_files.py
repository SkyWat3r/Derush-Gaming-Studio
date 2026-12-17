"""Publish exactly one user-facing XML; keep implementation stages in the cache."""
import shutil
import uuid
from pathlib import Path

FINAL_XML='DERUSH_FINAL.xml'
LEGACY_XMLS=('01_derush_silences.xml','01_strict_annote.xml',
    '02_derush_avec_contexte.xml','02_contexte_annote.xml',
    '02_pauses_sans_parole.xml','02_parole_annote.xml','03_audit_audio_separe.xml',
    '03_COUPE_PRUDENTE_optionnelle.xml')


def publish_xml(source,output):
    output=Path(output).resolve();source=Path(source).resolve()
    final=output/FINAL_XML
    if source!=final:
        staging=output/'_cache'/'exports';staging.mkdir(parents=True,exist_ok=True)
        temp=staging/('publication-'+uuid.uuid4().hex+'.tmp')
        try:
            shutil.copy2(source,temp)
            temp.replace(final)
        finally:temp.unlink(missing_ok=True)
    return final


def archive_legacy_xml(output):
    """Only move known app-generated names, never arbitrary user XML files."""
    output=Path(output).resolve();archive=output/'_cache'/'anciens_exports'
    moved={}
    for name in LEGACY_XMLS:
        old=output/name
        if not old.is_file():continue
        archive.mkdir(parents=True,exist_ok=True)
        target=archive/name
        if target.exists():target=archive/(old.stem+'-'+uuid.uuid4().hex[:8]+old.suffix)
        old.rename(target);moved[str(old)]=str(target)
    return moved
