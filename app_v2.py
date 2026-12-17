"""Qt desktop interface. Processing runs in a cancellable child process."""
import json, multiprocessing as mp, queue, shutil, sys, time, traceback
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices,QFont
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QTableWidget,QTableWidgetItem,QAbstractItemView,QFileDialog,QComboBox,QDoubleSpinBox,QCheckBox,QLineEdit,QProgressBar,QPlainTextEdit,QTabWidget,QHeaderView,QSplitter,QSpinBox,QScrollArea)
from pipeline import courir,inspecter_video,VIDEO_EXTS
from analyse_ia import lire_modeles,COULEURS
from audit_semantique import DEFAULT_VIDEO_CONTEXT
from run_control import RunControl
from strict_engine import PREMIERE_LABELS,NEUTRAL_LABEL,NEUTRAL_HEX
ROOT=Path(__file__).resolve().parent
SETTINGS=ROOT/'config_local.json'

def detect_exe():
    for folder in (ROOT,):
        for name in ('autoeditor.exe','AutoEditor.exe','auto-editor.exe'):
            if (folder/name).is_file():return str(folder/name)
    return shutil.which('auto-editor') or ''

def stamp(sec):
    s=round(sec);return f'{s//3600:02}:{s//60%60:02}:{s%60:02}'

def process_job(cfg,events,stop,pause=None,paused=None):
    control=RunControl(stop,pause,paused,lambda x:events.put((x,None))) if pause is not None else stop
    try:events.put(('success',courir(**cfg,stop=control,log=lambda x:events.put(('log',x)),progress=lambda x,y:events.put(('progress',(x,y))))))
    except InterruptedError:events.put(('cancel','Annulé'))
    except Exception:events.put(('error',traceback.format_exc()))

class Background(QThread):
    done=Signal(object)
    def __init__(self,fn):super().__init__();self.fn=fn
    def run(self):
        try:self.done.emit(self.fn())
        except Exception as ex:self.done.emit(ex)

class RushTable(QTableWidget):
    filesDropped=Signal(list)
    def __init__(self):
        super().__init__(0,4);self.setHorizontalHeaderLabels(['Rush / ordre narratif','Durée','Résolution','FPS'])
        self.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.setAcceptDrops(True)
    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls():e.acceptProposedAction()
    def dragMoveEvent(self,e):e.acceptProposedAction()
    def dropEvent(self,e):self.filesDropped.emit([u.toLocalFile() for u in e.mimeData().urls()]);e.acceptProposedAction()

class Studio(QMainWindow):
    def __init__(self):
        super().__init__();self.setWindowTitle('Dérush Gaming Studio — V2');self.resize(1280,900);self.setMinimumSize(1100,800)
        self.rushes=[];self.meta={};self.jobs=[];self.process=None;self.result=None;self.started=None
        self.events=mp.Queue();self.stop=mp.Event();self.pause_requested=mp.Event();self.paused=mp.Event();self.cfg={}
        try:self.cfg=json.loads(SETTINGS.read_text(encoding='utf-8'))
        except (OSError,ValueError):pass
        central=QWidget();self.setCentralWidget(central);root=QVBoxLayout(central);root.setContentsMargins(28,22,28,22);root.setSpacing(14)
        header=QLabel('Dérush Gaming Studio');header.setObjectName('heading');root.addWidget(header)
        subtitle=QHBoxLayout();root.addLayout(subtitle)
        subtitle.addWidget(QLabel('V2   /   Audio précis · analyse locale · montage Premiere Pro'),1)
        self.button(subtitle,'Légende des couleurs',lambda:self.tabs.setCurrentWidget(self.legend))
        split=QSplitter();root.addWidget(split,3)
        left=QWidget();lv=QVBoxLayout(left);split.addWidget(left);lv.addWidget(self.title('01   Rushs'))
        self.table=RushTable();lv.addWidget(self.table);self.table.filesDropped.connect(self.add_files)
        bar=QHBoxLayout();lv.addLayout(bar)
        for name,fn in [('Ajouter des MP4',self.choose_files),('Retirer',self.remove),('↑',lambda:self.move(-1)),('↓',lambda:self.move(1))]:self.button(bar,name,fn)
        self.total=QLabel('Glissez vos rushs ici');lv.addWidget(self.total)
        right=QWidget();form=QGridLayout(right);scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(right);split.addWidget(scroll);form.addWidget(self.title('02   Paramètres'),0,0,1,3)
        self.threshold=QDoubleSpinBox();self.threshold.setRange(.001,.999);self.threshold.setDecimals(3);self.threshold.setSingleStep(.01);self.threshold.setValue(float(self.cfg.get('threshold',.07)))
        self.margin=QDoubleSpinBox();self.margin.setRange(0,5);self.margin.setDecimals(2);self.margin.setValue(float(self.cfg.get('margin',.15)));self.margin.setSuffix(' s')
        self.whisper=QComboBox();self.whisper.addItems(['tiny','base','small','medium','large-v3']);self.whisper.setCurrentText(self.cfg.get('whisper','small'))
        self.ollama=QComboBox();self.ollama.setEditable(True);self.ollama.addItem(self.cfg.get('ollama',''))
        self.mode=QComboBox();self.mode.addItems(['A · Auto-Editor strict + audit','B · Pauses sans parole + audit']);self.mode.setCurrentIndex(1 if self.cfg.get('remove_nonspeech',False) else 0)
        self.mic=QSpinBox();self.mic.setRange(1,32);self.mic.setValue(int(self.cfg.get('mic_track',1)))
        self.pause=QDoubleSpinBox();self.pause.setRange(.2,30);self.pause.setDecimals(1);self.pause.setSuffix(' s');self.pause.setValue(float(self.cfg.get('pause_min',1.5)))
        self.regenerate=QComboBox();self.regenerate.addItems(['Réutiliser les analyses en cache (rapide)','Tout recalculer et remplacer les résultats'])
        self.regenerate.setToolTip('Le recalcul complet ignore les caches audio, Auto-Editor, Whisper, détection de parole et Ollama. Les vidéos sources et modèles installés restent intacts. Ce choix vaut pour le prochain lancement uniquement.')
        self.separate_audio=QCheckBox('Pistes audio séparées fiables (fichiers WAV)');self.separate_audio.setChecked(True)
        self.analysis=QCheckBox('Audit IA et libellés — Ollama ne change aucune coupe');self.analysis.setChecked(True)
        self.colors=QCheckBox('Colorer les clips dans Premiere (libellés XML)');self.colors.setChecked(True)
        self.colors.setToolTip('Sans signal particulier : Iris. Teinte souhaitée : #004B67 dans les préférences de libellés Premiere. Les autres couleurs nécessitent un indice de reprise, réaction, moment fort ou aparté.')
        self.markers=QCheckBox('Marquer aussi les événements confirmés');self.markers.setChecked(False)
        self.detailed=QCheckBox('Audit détaillé — chercher aussi les cas douteux');self.detailed.setChecked(self.cfg.get('high_recall',True))
        self.chaptercheck=QCheckBox('Grandes parties — 3 à 4 chapitres, 5 maximum');self.chaptercheck.setChecked(self.cfg.get('chapters',True))
        self.reviewcheck=QCheckBox('Marquer les suggestions « À vérifier »');self.reviewcheck.setChecked(self.cfg.get('review_markers',True))
        self.detailed.setToolTip('Ollama lit tout le texte. Un index sémantique global sélectionne les comparaisons utiles entre blocs et rushs. Petits blocs, réponses courtes et plan fixe : aucune subdivision en cascade. Les suggestions restent rouges, sans coupe automatique.')
        self.chaptercheck.setToolTip('Regroupe les petites transitions dans 3 ou 4 grandes parties sur toute la vidéo, avec 5 chapitres maximum. Moins si le contenu le justifie. Les suggestions de reprise restent séparées. Un titre inconnu devient « Partie N — à nommer ».')
        self.video_context=QPlainTextEdit();self.video_context.setPlainText(self.cfg.get('video_context') or DEFAULT_VIDEO_CONTEXT)
        self.video_context.setPlaceholderText('Ex. Gameplay et découverte : garder les essais de recettes, les réflexions et la progression. Retirer seulement les vrais ratés de prise et apartés hors vidéo.')
        self.video_context.setMinimumHeight(95);self.video_context.setMaximumHeight(115)
        self.video_context.setToolTip('Décris le type de vidéo, ce que le spectateur doit voir et ce que tu veux préserver. Ce contexte accompagne chaque lecture Ollama et les chapitres. Il est sauvegardé. Un changement refait seulement les analyses IA concernées. 6000 caractères maximum ; vide = gameplay et découverte.')
        self.analysis.toggled.connect(lambda checked:[w.setEnabled(checked) for w in (self.detailed,self.chaptercheck,self.reviewcheck,self.video_context)])
        for row,(name,w) in enumerate([('Seuil audio',self.threshold),('Marge',self.margin),('Whisper',self.whisper),('Ollama',self.ollama),('Découpage',self.mode),('Piste micro',self.mic),('Pause minimale',self.pause),('Régénération',self.regenerate)],1):form.addWidget(QLabel(name),row,0);form.addWidget(w,row,1,1,2)
        form.addWidget(QLabel('Contexte / intention\nde la vidéo'),9,0);form.addWidget(self.video_context,9,1,1,2)
        b=QPushButton('Actualiser les modèles');b.clicked.connect(self.refresh_models);form.addWidget(b,10,1,1,2)
        for row,w in enumerate([self.analysis,self.detailed,self.chaptercheck,self.reviewcheck,self.colors,self.markers,self.separate_audio],11):form.addWidget(w,row,0,1,3)
        self.exe=QLineEdit(self.cfg.get('exe') or detect_exe());self.output=QLineEdit(self.cfg.get('output',str(ROOT/'resultats')))
        for row,label,entry,isexe in [(18,'Auto-Editor',self.exe,True),(19,'Résultats',self.output,False)]:
            form.addWidget(QLabel(label),row,0);form.addWidget(entry,row,1)
            b=QPushButton('…');b.clicked.connect(lambda checked=False,e=entry,x=isexe:self.browse(e,x));form.addWidget(b,row,2)
        note=QLabel('L’audit et les repères ne changent aucune coupe. Relancer remplace DERUSH_FINAL.xml ; les analyses déjà calculées sont réutilisées.');note.setWordWrap(True);form.addWidget(note,20,0,1,3);form.setRowStretch(21,1);split.setSizes([720,480])
        root.addWidget(self.title('03   Traitement'));actions=QHBoxLayout();root.addLayout(actions)
        self.runbtn=self.button(actions,'Lancer le dérushage',self.run);self.runbtn.setObjectName('primary')
        self.pausebtn=self.button(actions,'Pause',self.toggle_pause);self.pausebtn.setEnabled(False)
        self.pausebtn.setToolTip('Termine l’opération en cours, puis met le traitement en pause à une frontière sûre. Cliquer sur Reprendre pour continuer. Le modèle peut rester chargé en mémoire GPU.')
        self.cancelbtn=self.button(actions,'Annuler',self.cancel);self.cancelbtn.setEnabled(False)
        self.status=QLabel('Prêt');actions.addWidget(self.status,1);self.elapsed=QLabel('');actions.addWidget(self.elapsed)
        self.progress=QProgressBar();self.progress.setValue(0);root.addWidget(self.progress)
        self.tabs=QTabWidget();root.addWidget(self.tabs,2);results=QWidget();rv=QVBoxLayout(results);self.tabs.addTab(results,'04   Résultats')
        self.report=QLabel('Les durées et catégories apparaîtront ici.');self.report.setWordWrap(True);rv.addWidget(self.report)
        privacy = QLabel("Avant partage, vérifiez le dossier de résultats. Le XML contient les chemins des rushs et les rapports peuvent contenir des transcriptions.")
        privacy.setWordWrap(True)
        rv.addWidget(privacy)
        rb=QHBoxLayout();rv.addLayout(rb)
        self.button(rb,'Ouvrir le dossier',lambda:self.open_path(self.output.text()))
        self.button(rb,'Ouvrir la timeline',lambda:self.open_path(self.result['xml']) if self.result else None)
        self.button(rb,'Propositions IA',lambda:self.open_path(Path(self.output.text())/'propositions_de_coupes.csv'))
        self.button(rb,'Coloration Premiere',lambda:self.open_path(ROOT/'PREMIERE_COULEURS.md'))
        self.logs=QPlainTextEdit();self.logs.setReadOnly(True);self.logs.setMaximumBlockCount(5000);self.tabs.addTab(self.logs,'Journal technique')
        self.annotations=QPlainTextEdit();self.annotations.setReadOnly(True);self.tabs.addTab(self.annotations,'Passages IA / sources')
        self.structure_view=QPlainTextEdit();self.structure_view.setReadOnly(True);self.structure_view.setPlainText('Les chapitres et transitions proposés apparaîtront ici, avec leurs positions dans la timeline finale.');self.tabs.addTab(self.structure_view,'Structure du montage')
        self.legend=self.legend_panel();self.tabs.addTab(self.legend,'Légende des couleurs')
        self.timer=QTimer(self);self.timer.timeout.connect(self.pump);self.timer.start(150)
        self.add_files(self.cfg.get('rushes',[]));self.refresh_models()
    def legend_panel(self):
        panel=QScrollArea();panel.setWidgetResizable(True)
        body=QWidget();grid=QGridLayout(body);grid.setContentsMargins(20,16,20,16);grid.setHorizontalSpacing(14);grid.setVerticalSpacing(14)
        grid.addWidget(self.title('Les couleurs dans ton montage'),0,0,1,3)
        descriptions={
            'ROUGE':'Toutes les propositions Ollama, idées répétées, phrases inachevées, apartés et clips sans transcription. Même les doutes sont rouges : écouter et décider avant de supprimer.',
            'BLEU':'Ancienne catégorie de répétition. Les répétitions proposées à la suppression sont désormais rouges.',
            'JAUNE':'Réaction comme « Oh regardez ! ». Vérifier les secondes qui précèdent dans le rush original.',
            'VERT':'Découverte, victoire ou moment important potentiel. À confirmer à l’image.',
            'VIOLET':'Blague, rire ou interaction drôle. Une répétition peut être volontairement humoristique.',
            'ORANGE':'Aparté probablement hors vidéo, passage ambigu ou contexte à vérifier.',
            'CYAN':'Continuité ou rappel explicite d’un sujet abordé dans un autre rush.'}
        entries=[(NEUTRAL_LABEL+' · Neutre',NEUTRAL_HEX,'Passage ordinaire : aucun signal particulier détecté. Cela ne signifie pas qu’il faut le supprimer.')]
        entries.extend((name.capitalize()+' · '+PREMIERE_LABELS[name],hexcolor,descriptions[name]) for name,(hexcolor,_) in COULEURS.items())
        for row,(name,color,description) in enumerate(entries,1):
            swatch=QLabel();swatch.setFixedSize(20,20);swatch.setStyleSheet(f'background-color:{color};border:1px solid #738294;border-radius:3px;')
            label=QLabel(name);label.setStyleSheet('font-weight:600;');label.setMinimumWidth(130)
            detail=QLabel(description);detail.setWordWrap(True)
            grid.addWidget(swatch,row,0,alignment=Qt.AlignmentFlag.AlignTop);grid.addWidget(label,row,1,alignment=Qt.AlignmentFlag.AlignTop);grid.addWidget(detail,row,2)
        footer=QLabel('Rouge = proposition à juger, pas suppression automatique. Les autres couleurs restent disponibles pour les repères locaux ; tout signal Ollama devient rouge. Sans transcription ne signifie pas forcément sans parole. Les teintes suivent ta palette Premiere ; Iris correspond au #004B67 souhaité. Rose est le nom Premiere utilisé pour le rouge.')
        footer.setWordWrap(True);grid.addWidget(footer,len(entries)+1,0,1,3)
        grid.setColumnStretch(2,1);grid.setRowStretch(len(entries)+2,1)
        panel.setWidget(body);return panel
    def title(self,text):w=QLabel(text);w.setObjectName('section');return w
    def button(self,layout,text,fn):b=QPushButton(text);b.clicked.connect(fn);layout.addWidget(b);return b
    def background(self,fn,cb):job=Background(fn);self.jobs.append(job);job.done.connect(cb);job.start()
    def choose_files(self):self.add_files(QFileDialog.getOpenFileNames(self,'Ajouter des rushs','','Vidéos (*.mp4 *.mov *.mkv *.m4v *.avi *.webm)')[0])
    def add_files(self,files):
        for raw in files:
            p=str(Path(raw).resolve())
            if Path(p).suffix.lower() not in VIDEO_EXTS or p in self.rushes:continue
            self.rushes.append(p);self.background(lambda p=p:(p,inspecter_video(Path(p))),self.metadata)
        self.render()
    def metadata(self,data):
        if isinstance(data,Exception):self.logs.appendPlainText('Média invalide : '+str(data));return
        self.meta[data[0]]=data[1];self.render()
    def render(self):
        self.table.setRowCount(len(self.rushes))
        for i,p in enumerate(self.rushes):
            m=self.meta.get(p,{})
            for j,v in enumerate([Path(p).name,stamp(m['duration']) if m else 'Lecture…',f'{m["width"]} × {m["height"]}' if m else '—',f'{m["fps"]:.6g}' if m else '—']):
                item=QTableWidgetItem(v);item.setToolTip(p);self.table.setItem(i,j,item)
        self.total.setText(f'{len(self.rushes)} rush(s) · Total : '+stamp(sum(self.meta.get(p,{}).get('duration',0) for p in self.rushes)))
    def remove(self):
        for i in sorted({x.row() for x in self.table.selectedIndexes()},reverse=True):self.rushes.pop(i)
        self.render()
    def move(self,d):
        i=self.table.currentRow();j=i+d
        if 0<=i<len(self.rushes) and 0<=j<len(self.rushes):self.rushes[i],self.rushes[j]=self.rushes[j],self.rushes[i];self.render();self.table.selectRow(j)
    def browse(self,e,x):
        p=QFileDialog.getOpenFileName(self,'Auto-Editor','','Exécutable (*.exe)')[0] if x else QFileDialog.getExistingDirectory(self,'Résultats')
        if p:e.setText(p)
    def refresh_models(self):
        def loaded(v):
            if isinstance(v,Exception):self.logs.appendPlainText('Ollama : '+str(v));return
            current=self.ollama.currentText();self.ollama.clear();self.ollama.addItems(v)
            if current in v:self.ollama.setCurrentText(current)
        self.background(lire_modeles,loaded)
    def open_path(self,p):QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(p).resolve())))
    def config(self):return dict(rushes=self.rushes[:],autoeditor=self.exe.text(),output=self.output.text(),threshold=self.threshold.value(),margin=self.margin.value(),whisper=self.whisper.currentText(),ollama=self.ollama.currentText(),protective=False,remove_nonspeech=self.mode.currentIndex()==1,pause_min=self.pause.value(),mic_track=self.mic.value(),audio_sidecars=self.separate_audio.isChecked(),colors=self.colors.isChecked(),markers=self.markers.isChecked(),analyze=self.analysis.isChecked(),force_recompute=self.regenerate.currentIndex()==1,high_recall=self.detailed.isChecked() and self.analysis.isChecked(),chapters=self.chaptercheck.isChecked() and self.analysis.isChecked(),review_markers=self.reviewcheck.isChecked(),video_context=self.video_context.toPlainText().strip())
    def save(self):
        cfg=self.config();cfg['force_recompute']=False;cfg['schema_version']=2;cfg['exe']=cfg.pop('autoeditor');SETTINGS.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8')
    def run(self):
        if not self.rushes or self.process and self.process.is_alive():return
        job_cfg=self.config();self.save();self.regenerate.setCurrentIndex(0);self.events=mp.Queue();self.stop=mp.Event();self.pause_requested=mp.Event();self.paused=mp.Event();self.started=time.monotonic();self.result=None;self.paused_seconds=0.;self.pause_started=None
        self.process=mp.Process(target=process_job,args=(job_cfg,self.events,self.stop,self.pause_requested,self.paused),daemon=True);self.process.start()
        self.runbtn.setEnabled(False);self.cancelbtn.setEnabled(True);self.pausebtn.setEnabled(True);self.pausebtn.setText('Pause');self.progress.setValue(0)
    def toggle_pause(self):
        if not self.process or not self.process.is_alive():return
        if self.pause_requested.is_set():
            self.pause_requested.clear();self.pausebtn.setText('Pause');self.status.setText('Reprise…')
        else:
            self.pause_requested.set();self.pausebtn.setText('Reprendre');self.status.setText('Pause demandée — fin de l’opération en cours…')
    def cancel(self):self.stop.set();self.pause_requested.clear();self.pausebtn.setEnabled(False);self.status.setText('Annulation…');self.cancel_at=time.monotonic()
    def show_annotations(self,folder):
        folder=Path(folder)
        annotations=json.loads((folder/'annotations.json').read_text(encoding='utf-8'))
        segments=json.loads((folder/'transcription_complete.json').read_text(encoding='utf-8'))
        lines=[]
        for a in annotations:
            status='À VÉRIFIER' if a.get('certainty')=='possible' else 'SIGNAL'
            lines.append(f'[{status}] Rush {a["file_id"]+1} · {stamp(a["start"])} → {stamp(a["end"])} · {a["couleur"]}\n{a["text"]}\n{a["raison"]}')
            idx=a.get('apparentement')
            if isinstance(idx,int) and 0<=idx<len(segments):
                s=segments[idx];lines.append(f'Référence : rush {s["file_id"]+1} à {stamp(s["start"])} — {s["text"]}')
            lines.append('')
        self.annotations.setPlainText('\n'.join(lines) or 'Aucun passage particulier détecté.')
        structure=folder/'structure.json'
        if structure.exists():
            data=json.loads(structure.read_text(encoding='utf-8'));lines=['Structure proposée · '+data.get('status',''),'']
            for c in data.get('chapters',[]):
                lines.append(f'{stamp(c["timeline_sec"])} · {c["title"]}\n{c["reason"]}\nRush {c["file_id"]+1}, source {stamp(c["source_start"])}\n')
            self.structure_view.setPlainText('\n'.join(lines))
    def pump(self):
        if self.started:
            now=time.monotonic();paused_now=now-self.pause_started if self.pause_started is not None else 0
            self.elapsed.setText('Écoulé '+stamp(now-self.started-self.paused_seconds-paused_now))
        if self.process and self.process.is_alive() and self.stop.is_set() and time.monotonic()-getattr(self,'cancel_at',time.monotonic())>2:
            self.process.terminate();self.process.join();self.finish('Annulé')
        try:
            while True:
                kind,v=self.events.get_nowait()
                if kind=='log':self.logs.appendPlainText(str(v))
                elif kind=='paused':
                    self.pause_started=time.monotonic();self.status.setText('En pause');self.pausebtn.setText('Reprendre')
                elif kind=='resumed':
                    if self.pause_started is not None:self.paused_seconds+=time.monotonic()-self.pause_started;self.pause_started=None
                    self.status.setText('Traitement en cours');self.pausebtn.setText('Pause')
                elif kind=='progress':
                    self.progress.setValue(v[0])
                    if not self.pause_requested.is_set():self.status.setText(v[1])
                elif kind=='success':
                    self.result=v;self.finish('Terminé');self.report.setText(f'Original : {stamp(v["original"])}   •   Strict : {stamp(v["strict"])}\nRésultat {v["mode"]} : {stamp(v["final"])}   •   Pauses retirées après Auto-Editor : {v.get("speech_removed",0):.2f} s   •   Supprimé : {stamp(v["removed"])}\n{v["segments"]} intervalles stricts   •   IA : {v["ai_status"]}\n'+'   ·   '.join(f'{c} : {n}' for c,n in v['categories'].items()))
                    self.report.setText(self.report.text()+f'\nIris — sans signal particulier : {v.get("neutral_clips",0)} clips')
                    self.report.setText(self.report.text()+f'\nSuggestions à vérifier : {v.get("review_suggestions",0)} · Repères de structure : {v.get("chapter_count",0)} ({v.get("chapter_status","désactivée")})')
                    self.show_annotations(v['output']);self.tabs.setCurrentIndex(0)
                elif kind in ('error','cancel'):
                    self.logs.appendPlainText(v);self.finish('Erreur — consulter le journal' if kind=='error' else 'Annulé')
                    if kind=='error':self.tabs.setCurrentIndex(1)
        except queue.Empty:pass
        if self.process and not self.process.is_alive() and not self.runbtn.isEnabled():
            if hasattr(self,'dead_since') and time.monotonic()-self.dead_since>2:self.finish('Processus arrêté — consulter le journal')
            else:self.dead_since=getattr(self,'dead_since',time.monotonic())
    def finish(self,status):
        self.status.setText(status);self.runbtn.setEnabled(True);self.cancelbtn.setEnabled(False);self.pausebtn.setEnabled(False);self.pausebtn.setText('Pause');self.started=None
        if hasattr(self,'dead_since'):del self.dead_since
    def closeEvent(self,event):
        self.save()
        if self.process and self.process.is_alive():self.stop.set();self.process.terminate();self.process.join()
        for job in self.jobs:job.wait(6000)
        event.accept()

STYLE='''QWidget {background:#15191f;color:#e5e9ef;font-family:"Segoe UI";font-size:13px;}
QLabel#heading {font-size:28px;font-weight:600;} QLabel#section {font-size:16px;font-weight:600;padding:10px 0;color:#a8bed4;}
QPushButton {background:#29323e;border:1px solid #3b4654;border-radius:4px;padding:9px 14px;} QPushButton:hover {background:#354253;} QPushButton:disabled {color:#697482;}
QPushButton#primary {background:#326d9d;border-color:#4383b6;font-weight:600;}
QLineEdit,QComboBox,QDoubleSpinBox {background:#1e252e;border:1px solid #3b4654;border-radius:3px;padding:7px;}
QTableWidget,QPlainTextEdit {background:#1b2129;border:1px solid #303a47;selection-background-color:#345572;}
QHeaderView::section {background:#252e38;padding:10px;border:0;} QProgressBar {background:#252e38;border:0;height:9px;text-align:center;} QProgressBar::chunk {background:#4c8ab8;}
QTabWidget::pane {border:1px solid #303a47;} QTabBar::tab {background:#202731;padding:10px 20px;} QTabBar::tab:selected {background:#344253;}'''

def main():
    mp.freeze_support();app=QApplication(sys.argv);app.setStyle('Fusion');app.setStyleSheet(STYLE);app.setFont(QFont('Segoe UI',10));w=Studio();w.show();sys.exit(app.exec())
if __name__=='__main__':main()
