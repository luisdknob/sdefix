#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify application of a BAP plan and UDP delivery in a small ISCC pilot."""
import sys

from run_e2b import lab, main
import os

if __name__ == '__main__':
    main(['--hosts-per-edge', '1', '--traffic-secs', '5',
          '--outdir', os.path.join(lab.OUTPUT, 'smoke-bap')] + sys.argv[1:])
