"""Read-only source preview for the disabled local Gen2 collector.

This does not create a data fence, verify WAV payloads, inspect labels, perform
training, or change evidence. Never interpret file presence as verification.
"""
from gen2_bark_roots_inventory import inventory
from gen2_barkprint_wave_headers import observe

LABEL_NAMES=('historical-active-labels-v1.json','rc33-excerpt-reviews.json',
             'sample-labels-v082.json','target-dog-validation-v1.json',
             'reviews-v02.jsonl','BarkPrint-validation-results.json',
             'BarkPrint-validation-batch2-results.json')

def preview(home, *, max_header_files=1000):
    roots=inventory(home)
    # A full root observation is not an immutable snapshot. This gate prevents
    # absence being inferred from a bounded or inaccessible traversal.
    root_state='partial' if roots['truncated'] or roots['access_errors'] else 'metadata_only'
    observations={}
    for root in roots['roots']:
        if root['state']!='observed':continue
        if root['root'] not in ('BarkPrint-Live','BarkPrint-Development','BarkMonitor','Documents/BarkMonitor-Archive'):continue
        observations[root['root']]={'wav_files_observed':root['wav_files'],
            'label_files_present':{name:root['config_file_counts'].get(name,0) for name in LABEL_NAMES}}
    headers=observe(home,max_files=max_header_files)
    return {'schema':1,'root_observation':root_state,'source_observations':observations,
            'header_sample':headers,'labels_content_verified':False,
            'file_inventory_verified':False,'clock_mapping_verified':False,
            'protection_and_exposure_verified':False,'collector_enabled':False,
            'production_ready':False}
