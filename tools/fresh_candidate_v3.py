"""Owner-local 32-feature Gen2 research fit, never a production action."""
import json
from pathlib import Path
from fresh_experiment_v3 import run, save_private

def main():
    try:
        report,model=run(Path.home(),candidate_v2=True,extended_features=True)
        report['feature_recipe']='rc72-acoustic32'
        if model is not None:
            report['private_research_directory']=str(save_private(Path.home(),report,model))
        print(json.dumps(report,sort_keys=True,allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError,json.JSONDecodeError) as error:
        print(json.dumps({'state':'stopped','reason':type(error).__name__,'production_ready':False}))

if __name__=='__main__':main()
