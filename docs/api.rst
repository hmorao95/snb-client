API reference
=============

Client
------

.. autoclass:: snb.SNBClient
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, retry_policy, logger, error_class,
      default_cache_ttl, force_user_agent

.. autofunction:: snb.dim_sel_text

Data objects
------------

.. autoclass:: snb.LastUpdate
   :members:

.. autoclass:: snb.Dimension
   :members:

.. autoclass:: snb.DimensionItem
   :members:

.. autoclass:: snb.CubeInfo
   :members:

Exceptions
----------

.. autoexception:: snb.SNBError
   :show-inheritance:

.. autoexception:: snb.SNBHTTPError
   :show-inheritance:

.. autoexception:: snb.CubeNotFoundError
   :show-inheritance:

.. autoexception:: snb.SNBBlockedError
   :show-inheritance:

Command line
------------

.. autofunction:: snb.cli.main

.. autofunction:: snb.cli.cli
