"""Bind one immutable LUT texture per draw for the Vulkan cache."""

from coherent_pica_fast import once


def lut_versions(source):
    source = once(source, '    SDL_GPUSampler *samp[3];',
                  '    SDL_GPUSampler *samp[3];\n    SDL_GPUTexture *light_table = nullptr;')
    source = once(source, '\nvoid update_luts(bool lighting, bool fog) {',
                  '\n#include "lab_lut_versions.inc"\n\nvoid update_luts(bool lighting, bool fog) {')
    source = once(source, '    update_luts(lighting, fog);', '''    d.light_table = interp_on ? nullptr : lab_lut_version(lighting, fog);
    if (!d.light_table) update_luts(lighting, fog);''')
    source = once(source, '{d.tex[2], d.samp[2]}, {lut_tex, nearest_clamp}};',
                  '{d.tex[2], d.samp[2]}, {d.light_table ? d.light_table : lut_tex, nearest_clamp}};')
    # Midpoint draws keep the original texture; the cache is not used when interpolation is enabled.
    return source
