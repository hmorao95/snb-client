API reference
=============

Client
------

.. autoclass:: snb.SNBClient
   :members:
   :undoc-members:
   :show-inheritance:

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

.. autofunction:: snb.__main__.main

.. autofunction:: snb.__main__.cli
