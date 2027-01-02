"""RC72 acoustic extension, extracted without dashboard initialization."""
import math

def extra_acoustic_features(samples):
    # Downsample by averaging to 8 kHz, as for the existing fingerprint.
    x=[sum(samples[i:i+6])/6 for i in range(0,len(samples)-5,6)]
    if len(x)<4000: raise ValueError('Short audio')
    mean=sum(x)/len(x); x=[v-mean for v in x]; energy=sum(v*v for v in x)
    if energy<=1e-12: raise ValueError('Silent sample')
    rms=math.sqrt(energy/len(x)); crest=max(abs(v) for v in x)/rms
    zcr=sum((a<0)!=(b<0) for a,b in zip(x,x[1:]))/(len(x)-1)
    bands=[]; envelopes=[]; spectra=[]
    freqs=(125,250,500,750,1000,1500,2000,2750,3500)
    coeffs=[2*math.cos(2*math.pi*f/8000) for f in freqs]
    window=[.5-.5*math.cos(2*math.pi*i/319) for i in range(320)]
    for i in range(0,len(x)-319,320):
        frame=x[i:i+320]; envelopes.append(math.sqrt(sum(v*v for v in frame)/320))
        frame=[v*w for v,w in zip(frame,window)]; powers=[]
        for c in coeffs:
            a=b=0.0
            for v in frame: a,b=v+c*a-b,a
            powers.append(max(0,a*a+b*b-c*a*b))
        total=sum(powers)
        if total>1e-12: spectra.append([v/total for v in powers])
    if not spectra: raise ValueError('No spectral data')
    bands=[sum(v[j] for v in spectra)/len(spectra) for j in range(len(freqs))]
    changes=[sum(abs(a-b) for a,b in zip(u,v))/2 for u,v in zip(spectra,spectra[1:])]
    envmax=max(envelopes); env=[v/envmax for v in envelopes]
    return bands+[zcr,min(crest/15,1),sum(changes)/max(1,len(changes)),sum(abs(a-b) for a,b in zip(env,env[1:]))/max(1,len(env)-1),sum(v>.5 for v in env)/len(env)]
