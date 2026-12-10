# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""Services of ADONIS for an editor (:mod:`adonis_gui.service`).

.. currentmodule:: adonis_gui.service

The layer between an editor (the web GUI of ADONIS) and the Simulator of
:mod:`midas.design.adonis`, without a GUI framework:

- the description of the configuration models, from which an editor renders its forms
  (:func:`describe`, :class:`FieldSpec`),
- the document, the YAML data of a configuration, with its validation reporting each problem at
  its path in the document (:func:`validate`, :class:`Issue`),
- jobs that propagate, optimise or export a document in worker processes, with their log,
  progress and results as plain data (:class:`JobManager`, :class:`RunSettings`).

Description of the configuration
--------------------------------

.. autosummary::
   :toctree: generated/
   :template: custom-class-template.rst

   FieldKind
   FieldSpec
   DimensionSpec
   ModelHelp

.. autosummary::
   :toctree: generated/

   describe
   default_data
   default_model_data
   family_types
   lookup_type
   model_help

Documents
---------

.. autosummary::
   :toctree: generated/
   :template: custom-class-template.rst

   Issue
   YamlError
   ParameterParts

.. autosummary::
   :toctree: generated/

   load_yaml
   dump_yaml
   validate
   get_at
   set_at
   delete_at
   format_path
   defined_names
   examples
   parameter_parts
   parameter_data

Jobs
----

.. autosummary::
   :toctree: generated/
   :template: custom-class-template.rst

   JobManager
   Job
   JobStatus
   RunSettings
"""

from ._describe import (
    DimensionSpec,
    FieldKind,
    FieldSpec,
    ModelHelp,
    default_data,
    default_model_data,
    describe,
    family_types,
    lookup_type,
    model_help,
)
from ._document import (
    DocPath,
    Issue,
    YamlError,
    defined_names,
    delete_at,
    dump_yaml,
    examples,
    format_path,
    get_at,
    load_yaml,
    set_at,
    validate,
)
from ._jobs import Job, JobManager, JobStatus
from ._parameters import ParameterParts, parameter_data, parameter_parts
from ._worker import JOB_KINDS, RunSettings

__all__ = [
    "DimensionSpec",
    "FieldKind",
    "FieldSpec",
    "ModelHelp",
    "default_data",
    "default_model_data",
    "describe",
    "family_types",
    "lookup_type",
    "model_help",
    "DocPath",
    "Issue",
    "YamlError",
    "defined_names",
    "delete_at",
    "dump_yaml",
    "examples",
    "format_path",
    "get_at",
    "load_yaml",
    "set_at",
    "validate",
    "Job",
    "JobManager",
    "JobStatus",
    "ParameterParts",
    "parameter_data",
    "parameter_parts",
    "JOB_KINDS",
    "RunSettings",
]
