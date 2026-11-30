"""Deterministic end-to-end inspection check, using an isolated SQLite file."""
import csv, io, json, sys
from pathlib import Path
from uuid import uuid4
from math import isclose
import cv2
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data'/'controlled_demo_acceptance'
OUTPUT.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT))
from database.engine import Base, build_engine, get_db_session
import database.models
from database.models import Inspection, InspectionSession
from core.garment_charts import create_operator_standard
from core.inspection_sessions import start_session
from core.demo_garment_measurement import inspect_tshirt, simulated_qc
from core.garment_inspection import save_demo_garment, simulated_garment_scale
from core.reporting import export_inspections_to_csv, generate_inspection_pdf

scale=15.8
standard={'body_length':70,'body_length_lower_tolerance':1,'body_length_upper_tolerance':1,
          'chest_width':52,'chest_width_lower_tolerance':1,'chest_width_upper_tolerance':1}
db_file=OUTPUT/'isolated_demo_acceptance.sqlite3'
if db_file.exists(): db_file.unlink()
engine=build_engine(f'sqlite:///{db_file}')
Base.metadata.create_all(engine)
ids=[]; observed=[]
with get_db_session(engine) as db:
    chart=create_operator_standard(db,category='SHIRT',size='M',operator='Demo QA',common_tolerance=1,dimensions=[
     {'dimension':'body_length','target_cm':70,'required':True,'basis':'direct'},
     {'dimension':'chest_width','target_cm':52,'required':True,'basis':'direct','offset_cm':2.5}])
    session=start_session(db,chart,name='Controlled simulated PASS and FAIL',operator_name='Demo QA')
    session.demo_pixels_per_cm=scale;db.flush()
    entry=chart.entries[0]
    for file,expect in [('01_SHIRT_M_EXPECT_PASS.png','PASS'),('02_SHIRT_M_EXPECT_FAIL.png','FAIL')]:
        img=cv2.imread(str(ROOT/'tests'/'fixtures'/'controlled_demo'/file))
        assert img is not None
        result=inspect_tshirt(img)
        qc=simulated_qc(result,scale,standard)
        assert qc['overall_status']==f'SIMULATED {expect}',(file,qc)
        saved=save_demo_garment(db,chart=chart,declared=entry,image=img,result=result,
             scale=simulated_garment_scale(scale,(img.shape[1],img.shape[0])),operator='Demo QA',
             inspection_session_id=session.id,request_id=uuid4(),source=f'fixture:{file}',camera_id='fixture')
        db.flush()
        assert saved.overall_status==expect,(saved.overall_status,expect)
        ids.append(saved.id)
        observed.append({'fixture':file,'expected_status':expect,'inspection_number':saved.inspection_number,
              'body_length_px':result.body_length_px,'chest_width_px':result.chest_width_px,
              'body_length_simulated_cm':qc['measurements']['body_length']['cm'],
              'chest_width_simulated_cm':qc['measurements']['chest_width']['cm'],
              'status':saved.overall_status})
with get_db_session(engine) as db:
    rows=db.scalars(select(Inspection).options(
        selectinload(Inspection.measurements),selectinload(Inspection.garment_evidence),
        selectinload(Inspection.product_variant),selectinload(Inspection.specification),
        selectinload(Inspection.calibration_profile)).where(Inspection.id.in_(ids)).order_by(Inspection.id)).all()
    assert len(rows)==2
    assert len({r.inspection_number for r in rows})==2
    assert {r.inspection_session_id for r in rows}=={session.id}
    assert all(r.garment_evidence.snapshot['measurement_mode']=='SIMULATION' for r in rows)
    for row, item in zip(rows,observed):
        assert row.overall_status == item['expected_status']
        evidence=row.garment_evidence.snapshot['measurements']
        for key in ('body_length','chest_width'):
            assert isclose(evidence[key]['actual_cm'], item[f'{key}_simulated_cm'],abs_tol=1e-6)
            assert isclose(evidence[key]['actual_px'], item[f'{key}_px'],abs_tol=1e-6)
        pdf_path=generate_inspection_pdf(row, OUTPUT/f'{row.inspection_number}.pdf')
        content='\n'.join(page.extract_text() or '' for page in PdfReader(str(pdf_path)).pages)
        assert 'SIMULATED '+row.overall_status in content
        assert 'SIMULATED ONLY' in content
        assert 'calibrated planar surface' not in content
        for key in ('body_length','chest_width'):
            assert f"{evidence[key]['actual_cm']:.2f} cm" in content
        item['pdf']=pdf_path.name
    csv_text=export_inspections_to_csv(rows)
    (OUTPUT/'acceptance_inspections.csv').write_text(csv_text,encoding='utf-8')
    parsed=list(csv.DictReader(io.StringIO(csv_text)))
    assert len(parsed)==2
    assert [row['overall_status'] for row in parsed]==['SIMULATED PASS','SIMULATED FAIL']
    assert [row['inspection_number'] for row in parsed]==[o['inspection_number'] for o in observed]
    for item,entry in zip(observed,parsed):
        pix=json.loads(entry['pom_pixel_evidence_json'])
        for key in ('body_length','chest_width'):
            assert isclose(pix[key]['actual_cm'],item[f'{key}_simulated_cm'],abs_tol=1e-6)
            assert isclose(pix[key]['actual_px'],item[f'{key}_px'],abs_tol=1e-6)
    sess=db.get(InspectionSession,session.id)
    assert sess.active_chart_id == chart.id
    assert sess.demo_pixels_per_cm == scale
    assert sess.status=='ACTIVE'

# Explicit asymmetric tolerance regression, uses independent synthetic pixel numbers
from core.demo_garment_measurement import DemoMeasurement
import numpy as np
synth=DemoMeasurement(body_length_px=69.25*scale,chest_width_px=52*scale,
 body_length_endpoints=None,chest_width_endpoints=None,mask=np.zeros((4,4),dtype=np.uint8),
 preview=np.zeros((4,4,3),dtype=np.uint8),diagnostics={})
regstd={**standard,'body_length_lower_tolerance':0.5,'body_length_upper_tolerance':1.0}
assert simulated_qc(synth,scale,regstd)['overall_status']=='SIMULATED FAIL'
synth2=DemoMeasurement(body_length_px=70.75*scale,chest_width_px=52*scale,
 body_length_endpoints=None,chest_width_endpoints=None,mask=synth.mask,preview=synth.preview,diagnostics={})
assert simulated_qc(synth2,scale,regstd)['overall_status']=='SIMULATED PASS'
(OUTPUT/'acceptance_results.json').write_text(json.dumps({'scale_px_per_cm':scale,'standard':standard,'session_id':session.id,'inspections':observed,
 'checks':['both fixtures automatically measured','one shared standard and scale','PASS and FAIL saved in same session','PDF matched database actual cm','CSV matched database pixel and cm','simulated PDF avoids physical calibration claim','asymmetric tolerances tested']},indent=2))
for o in observed: print(o)
print('ACCEPTANCE CHECKS PASSED. SESSION',session.id,'DB',db_file)
