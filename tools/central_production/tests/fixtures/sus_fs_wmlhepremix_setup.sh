#!/bin/bash

# Binds for singularity containers
# Mount /afs, /eos, /cvmfs, /etc/grid-security for xrootd
export APPTAINER_BINDPATH='/afs,/cvmfs,/cvmfs/grid.cern.ch/etc/grid-security:/etc/grid-security,/eos,/etc/pki/ca-trust,/run/user,/var/run/user'

#############################################################
#   This script is used by McM when it performs automatic   #
#  validation in HTCondor or submits requests to computing  #
#                                                           #
#      !!! THIS FILE IS NOT MEANT TO BE RUN BY YOU !!!      #
# If you want to run validation script yourself you need to #
#     get a "Get test" script which can be retrieved by     #
#  clicking a button next to one you just clicked. It will  #
# say "Get test command" when you hover your mouse over it  #
#      If you try to run this, you will have a bad time     #
#############################################################

cd /afs/cern.ch/cms/PPD/PdmV/work/McM/submit/SUS-Run3Summer22EEFSwmLHEPremix-00001/

# Make voms proxy
voms-proxy-init --voms cms --out $(pwd)/voms_proxy.txt --hours 4
export X509_USER_PROXY=$(pwd)/voms_proxy.txt

# Download fragment from McM
curl -s -k https://cms-pdmv-prod.web.cern.ch/mcm/public/restapi/requests/get_fragment/SUS-Run3Summer22EEFSwmLHEPremix-00001 --retry 3 --create-dirs -o Configuration/GenProduction/python/SUS-Run3Summer22EEFSwmLHEPremix-00001-fragment.py
[ -s Configuration/GenProduction/python/SUS-Run3Summer22EEFSwmLHEPremix-00001-fragment.py ] || exit $?;

# Dump actual test code to a SUS-Run3Summer22EEFSwmLHEPremix-00001_test.sh file that can be run in Singularity
cat <<'EndOfTestFile' > SUS-Run3Summer22EEFSwmLHEPremix-00001_test.sh
#!/bin/bash

export SCRAM_ARCH=el8_amd64_gcc10

source /cvmfs/cms.cern.ch/cmsset_default.sh
echo $HOSTNAME
if [ -r CMSSW_12_4_16/src ] ; then
  echo release CMSSW_12_4_16 already exists
else
  scram p CMSSW CMSSW_12_4_16
fi
cd CMSSW_12_4_16/src
eval `scram runtime -sh`

mv ../../Configuration .
scram b
cd ../..

# Maximum validation runtime: 28800s
# Minimum validation runtime: 600s
# Output events to run for the validation job (from application's setting): 100
# Event efficiency: Computed using the request efficiency and its error.
# Event efficiency: `efficiency - (2 * efficiency_error)`: `0.4 - (2 * 0)` = 0.4
# Input events: `int(output_events / event_efficiency)`: `int(100 / 0.4)` = 250
# Time per event (s): Computed adding all the time_per_event values on every sequence
# Time per event (s): 1.82
# Initial target input events: 250
# Initial target output events: 100
# Validation runtime will not run for long enough than expected, extending the time
# Target input events changed to: `minimum_runtime / time_per_event * number_of_threads`: `600 / 1.82 * 1` = 329
# Target output events changed to: `target_input_events * event_efficiency`: `329 * 0.4` = 132
# Final target input events: 329
# Final target output events: 131
# This validation will be computed based on the target output events!
EVENTS=131


# cmsDriver command
cmsDriver.py Configuration/GenProduction/python/SUS-Run3Summer22EEFSwmLHEPremix-00001-fragment.py --eventcontent AODSIM --customise Configuration/DataProcessing/Utils.addMonitoring --datatier AODSIM --conditions 124X_mcRun3_2022_realistic_postEE_v1 --beamspot Realistic25ns13p6TeVEarly2022Collision --step LHE,GEN,SIM,RECOBEFMIX,DIGI,DATAMIX,L1,DIGI2RAW,L1Reco,RECO --procModifiers premix_stage2,siPixelQualityRawToDigi --geometry DB:Extended --datamix PreMix --era Run3_FastSim --python_filename SUS-Run3Summer22EEFSwmLHEPremix-00001_1_cfg.py --fileout file:SUS-Run3Summer22EEFSwmLHEPremix-00001.root --number 329 --number_out 131 --pileup_input "dbs:/Neutrino_E-10_gun/Run3Summer21PrePremix-Summer22FS_124X_mcRun3_2022_realistic_v12-v2/GEN-SIM-DIGI-RAW" --fast --pileup_input "dbs:/Neutrino_E-10_gun/Run3Summer21PrePremix-Summer22FS_124X_mcRun3_2022_realistic_v12-v2/GEN-SIM-DIGI-RAW" --no_exec --mc || exit $? ;

# End of SUS-Run3Summer22EEFSwmLHEPremix-00001_test.sh file
EndOfTestFile

# Make file executable
chmod +x SUS-Run3Summer22EEFSwmLHEPremix-00001_test.sh

if [ -e "/cvmfs/unpacked.cern.ch/registry.hub.docker.com/cmssw/el8:amd64" ]; then
  CONTAINER_NAME="el8:amd64"
elif [ -e "/cvmfs/unpacked.cern.ch/registry.hub.docker.com/cmssw/el8:x86_64" ]; then
  CONTAINER_NAME="el8:x86_64"
else
  echo "Could not find amd64 or x86_64 for el8"
  exit 1
fi
export SINGULARITY_CACHEDIR="/tmp/$(whoami)/singularity"
singularity run --no-home /cvmfs/unpacked.cern.ch/registry.hub.docker.com/cmssw/$CONTAINER_NAME $(echo $(pwd)/SUS-Run3Summer22EEFSwmLHEPremix-00001_test.sh)
