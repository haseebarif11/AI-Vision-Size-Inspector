"""Versioned points of measurement for upright, flat garments."""

from dataclasses import dataclass


@dataclass(frozen=True)
class POM:
    instruction: str
    endpoints: tuple[str, str]
    path: bool = False
    offset: bool = False
    view: str | None = None
    double_flat: bool = False


PROTOCOL_VERSION = "flat-garment-v1"
PROTOCOLS = {
    "SHIRT": {
        "body_length": POM("Measure vertically from the left high shoulder point beside the neck to the hem.",
                           ("left_high_shoulder", "hem_below_shoulder")),
        "chest_width": POM("Measure straight across the body at the approved offset below the lower armhole.",
                           ("left_chest_edge", "right_chest_edge"), offset=True, double_flat=True),
        "shoulder_width": POM("Measure straight between shoulder/sleeve seam joins.",
                              ("left_shoulder_join", "right_shoulder_join")),
        "sleeve_length_left": POM("Measure straight from the image-left shoulder seam join to the outer cuff corner.",
                                  ("left_shoulder_join", "left_outer_cuff")),
        "sleeve_length_right": POM("Measure straight from the image-right shoulder seam join to the outer cuff corner.",
                                   ("right_shoulder_join", "right_outer_cuff")),
        "sleeve_opening_width_left": POM("Measure straight across the image-left cuff opening between its outer and inner corners.",
                                          ("left_outer_cuff", "left_inner_cuff")),
        "sleeve_opening_width_right": POM("Measure straight across the image-right cuff opening between its outer and inner corners.",
                                           ("right_outer_cuff", "right_inner_cuff")),
        "sleeve_seam_length_left": POM("Trace the approved visible sleeve seam from the image-left shoulder join to the outer cuff.",
                                       ("left_shoulder_join", "left_outer_cuff"), path=True),
        "sleeve_seam_length_right": POM("Trace the approved visible sleeve seam from the image-right shoulder join to the outer cuff.",
                                        ("right_shoulder_join", "right_outer_cuff"), path=True),
        "neck_width": POM("Measure between the collar or neckline join points at the shoulders.",
                          ("left_neck_join", "right_neck_join")),
        "body_waist_width": POM("Measure across the torso at the approved offset above the bottom hem.",
                               ("left_waist_edge", "right_waist_edge"), offset=True, double_flat=True),
        "bottom_hem_width": POM("Measure straight between the two body hem corners.",
                                ("left_hem_corner", "right_hem_corner"), double_flat=True),
    },
    "TROUSER": {
        "flat_waist_width": POM("Measure straight across the top waistband between the outer corners.",
                               ("left_waistband_corner", "right_waistband_corner"), double_flat=True),
        "hip_width": POM("Measure straight across both sides at the approved offset below the waistband.",
                         ("left_hip_edge", "right_hip_edge"), offset=True, double_flat=True),
        "front_rise": POM("Trace the visible front rise seam from center waistband to the crotch junction.",
                          ("front_waistband_center", "crotch_junction"), path=True, view="Front"),
        "back_rise": POM("Trace the visible back rise seam from center waistband to the crotch junction.",
                         ("back_waistband_center", "crotch_junction"), path=True, view="Back"),
        "inseam_length": POM("Trace the image-left inner leg seam from the crotch junction to its hem.",
                             ("crotch_junction", "inner_leg_hem"), path=True),
        "outseam_length": POM("Trace the image-left outer leg seam from waistband corner to outer hem.",
                              ("left_waistband_corner", "outer_leg_hem"), path=True),
        "upper_thigh_width": POM("Measure across the image-left leg at the approved vertical offset below the crotch.",
                                 ("outer_thigh_edge", "inner_thigh_edge"), offset=True),
        "knee_width": POM("Measure across the image-left leg at the approved vertical offset below the crotch.",
                          ("outer_knee_edge", "inner_knee_edge"), offset=True),
        "leg_opening_width": POM("Measure across the image-left cuff from outer to inner hem corner.",
                                  ("outer_leg_hem", "inner_leg_hem")),
        "overall_length": POM("Measure the vertical drop from the top of the image-left waistband to the lowest hem.",
                              ("top_waistband_level", "lowest_hem_level")),
    },
}
