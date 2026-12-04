"""Prints the versions of the packages the pipeline needs (run by --check with the Python of the pipeline)."""
import platform
import pandas, numpy, pptx, PIL, shapely, openpyxl  # noqa: F401,E401
import pycrate_mobile, pycrate_asn1dir  # noqa: F401,E401

print(f'Python {platform.python_version()}, pandas {pandas.__version__}, numpy {numpy.__version__}, pycrate ok')
