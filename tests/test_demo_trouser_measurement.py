"""Regression tests for the independent two-POM simulated trouser demo."""
from uuid import uuid4
import cv2
import numpy as np
import pytest

from core.demo_garment_measurement import inspect_trouser, simulated_qc


def trouser_scene(width_delta=0):
    canvas = np.full((900, 650, 3), 240, np.uint8)
    contour = np.array([[200-width_delta,85],[450+width_delta,85],[475+width_delta,430],
                        [447+width_delta,780],[425+width_delta,835],[347,835],
                        [326,485],[305,485],[277,835],[198-width_delta,835],
                        [173-width_delta,780],[174-width_delta,430]], np.int32)
    cv2.fillPoly(canvas, [contour], (35,45,65))
    return canvas


def test_automatic_waist_and_length_no_manual_points():
    result = inspect_trouser(trouser_scene())
    assert result.overall_length_px == pytest.approx(748, abs=4)
    assert result.flat_waist_width_px == pytest.approx(251, abs=4)
    assert result.overall_length_endpoints and result.flat_waist_width_endpoints
    assert result.diagnostics['quality'] == 'supported'


def test_simulated_trouser_pass_and_fail_using_one_fixed_scale():
    measured = inspect_trouser(trouser_scene())
    scale = 7.5
    standards = {'overall_length': measured.overall_length_px / scale,
                 'flat_waist_width': measured.flat_waist_width_px / scale,
                 'overall_length_tolerance': 1, 'flat_waist_width_tolerance': 1}
    assert simulated_qc(measured, scale, standards)['overall_status'] == 'SIMULATED PASS'
    large = inspect_trouser(trouser_scene(width_delta=18))
    assert large.overall_length_px is not None
    assert simulated_qc(large, scale, standards)['overall_status'] == 'SIMULATED FAIL'
    assert simulated_qc(measured, 0, standards)['overall_status'] == 'SIMULATED INCOMPLETE'


def test_rejects_solid_skirt_like_shape_without_two_legs():
    canvas = np.full((900,650,3),240,np.uint8)
    cv2.rectangle(canvas, (200,85), (450,835), (35,45,65), -1)
    result = inspect_trouser(canvas)
    assert not result.success
    assert 'two separate lower legs' in ' '.join(result.diagnostics['reasons']).lower()


def test_trouser_demo_inspection_persistence(tmp_path):
    from core.garment_charts import create_operator_standard
    from core.garment_inspection import save_demo_garment, simulated_garment_scale
    from core.inspection_sessions import start_session
    from core.reporting import export_inspections_to_csv, generate_inspection_pdf
    from database.engine import Base, build_engine, get_db_session
    from database.models import Inspection
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    engine=build_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    img=trouser_scene()
    result=inspect_trouser(img)
    ppc=7.5
    with get_db_session(engine) as db:
        chart=create_operator_standard(db,category='TROUSER',size='32',operator='tester',common_tolerance=1,
            dimensions=[
                {'dimension':'overall_length','target_cm':result.overall_length_px/ppc,'required':True,'basis':'direct'},
                {'dimension':'flat_waist_width','target_cm':result.flat_waist_width_px/ppc,'required':True,'basis':'direct'}])
        active=start_session(db,chart,name='trouser demo',operator_name='tester')
        saved=save_demo_garment(db,chart=chart,declared=chart.entries[0],image=img,result=result,
            scale=simulated_garment_scale(ppc,(img.shape[1],img.shape[0])),operator='tester',
            inspection_session_id=active.id,request_id=uuid4(),source='synthetic',camera_id='synthetic')
        rid=saved.id
    with get_db_session(engine) as db:
        record=db.scalar(select(Inspection).options(selectinload(Inspection.garment_evidence),
                      selectinload(Inspection.measurements)).where(Inspection.id==rid))
        assert record.overall_status == 'PASS'
        assert record.garment_evidence.snapshot['automatic_measurement']['engine'] == result.method
        csv_data=export_inspections_to_csv([record])
        assert 'SIMULATED' in csv_data
        report=generate_inspection_pdf(record,tmp_path/'trouser-report.pdf')
        assert report.read_bytes().startswith(b'%PDF')


def test_two_generated_flat_lay_trousers_have_automatic_geometry():
    from pathlib import Path
    root=Path(__file__).resolve().parent/'fixtures'/'trouser_demo'
    for name in ('navy_blue_dress_pants_flat_lay.png','navy_straight_leg_trousers.png'):
        result=inspect_trouser(root/name)
        assert result.overall_length_px is not None
        assert result.flat_waist_width_px is not None
        assert result.flat_waist_width_px < .85 * result.diagnostics['bbox_xywh'][2]
