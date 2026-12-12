# Copyright (c) 2026, Agilasoft Cloud Technologies and contributors
# License: MIT. See license.txt

"""Studio save must keep Hide descendants on tree rules and on the synced User Permission.

Fails while save_group normalizes rules before it knows which DocTypes are trees.
The read checks at the bottom follow Frappe v16.65.0 and v15.130.1: a user
permission on a nested set with Hide descendants off adds every descendant, and
list/form checks allow those descendants and documents linked to them.
"""

from __future__ import annotations

import json
import sys
import types
import unittest
from datetime import datetime


MANAGER = "manager@example.com"
MEMBER = "member@example.com"
PARENT = "Parent Co"
CHILD = "Child Co"
GRANDCHILD = "Grandchild Co"


def _cint(value, default=0):
	# frappe/utils/data.py cint, v16.65.0 lines 1166-1192
	if value is None:
		return default
	try:
		return int(value)
	except Exception:
		try:
			return int(float(value))
		except Exception:
			return default


def _cstr(value, encoding="utf-8"):
	# frappe/utils/data.py as_unicode, v16.65.0 lines 2956-2965
	if isinstance(value, str):
		return value
	if value is None:
		return ""
	if isinstance(value, bytes):
		return str(value, encoding)
	return str(value)


def _get_datetime(value=None):
	# frappe/utils/data.py get_datetime, v16.65.0 lines 151-185, for the shapes this save uses
	if value is None:
		return datetime.now()
	if isinstance(value, datetime):
		return value
	return datetime.fromisoformat(str(value))


class PermissionError(Exception):
	pass


class ValidationError(Exception):
	pass


class DoesNotExistError(Exception):
	pass


class TimestampMismatchError(Exception):
	pass


class DuplicateEntryError(Exception):
	pass


class Flags(dict):
	"""frappe.model.document flags support attribute assignment and .get."""

	def __getattr__(self, key):
		return self[key] if key in self else None

	def __setattr__(self, key, value):
		self[key] = value


class Row:
	def __init__(self, data):
		self._data = data

	def __getattr__(self, key):
		try:
			return self._data[key]
		except KeyError as error:
			raise AttributeError(key) from error


class Meta:
	"""DocType meta. is_nested_set is frappe/model/meta.py v16.65.0 lines 863-864.

	Tree DocTypes gain lft and rgt from DocType.add_nestedset_fields,
	frappe/core/doctype/doctype/doctype.py v16.65.0 lines 1034-1051.
	"""

	def __init__(self, name, is_tree, link_fields=None):
		self.name = name
		self.istable = 0
		self.issingle = 0
		self.is_tree = 1 if is_tree else 0
		self.fields = ["lft", "rgt", "is_group"] if is_tree else []
		self.link_fields = link_fields or []

	def has_field(self, fieldname):
		return fieldname in self.fields

	def is_nested_set(self):
		return self.has_field("lft") and self.has_field("rgt")

	def get_link_fields(self):
		return list(self.link_fields)

	def get_title_field(self):
		# frappe/model/meta.py v16.65.0 lines 375-384. These DocTypes title on name.
		return "name"


METAS = {
	"Company": Meta("Company", is_tree=True),
	"Role": Meta("Role", is_tree=False),
	"Sales Invoice": Meta(
		"Sales Invoice",
		is_tree=False,
		link_fields=[
			{
				"fieldname": "company",
				"options": "Company",
				"ignore_user_permissions": 0,
				"label": "Company",
			}
		],
	),
}


class World:
	def __init__(self):
		self.reset()

	def reset(self):
		self.rows = {}
		self.roles = {
			MANAGER: ["System Manager"],
			MEMBER: ["Accounts User"],
		}
		self.session_user = MANAGER
		self.modified = datetime(2026, 12, 12, 0, 0, 0)

	def add(self, doctype, name, **fields):
		self.rows.setdefault(doctype, {})[name] = {"name": name, "doctype": doctype, **fields}
		return self.rows[doctype][name]

	def documents(self, doctype):
		return self.rows.setdefault(doctype, {})


WORLD = World()


def _install_frappe_stub():
	if "frappehero.permission_studio.api" in sys.modules:
		return

	def value_of(row, field):
		if isinstance(row, dict):
			return row.get(field)
		return row.get(field)

	def values_match(actual, expected):
		if isinstance(expected, (list, tuple)) and expected and expected[0] in {"in", "!=", ">", "<"}:
			operator, operand = expected
			if operator == "in":
				return actual in operand
			if operator == "!=":
				return actual != operand
			if operator == ">":
				return actual is not None and actual > operand
			if operator == "<":
				return actual is not None and actual < operand
		# Link equality treats NULL and "" alike. db_query.py v16.65.0 lines 997-999
		# coerce a Link "=" value with cstr, and an empty value still matches NULL.
		if actual == expected:
			return True
		if actual in (None, "") and expected in (None, ""):
			return True
		return False

	def matching(doctype, filters):
		found = []
		for row in WORLD.documents(doctype).values():
			if all(values_match(value_of(row, field), expected) for field, expected in (filters or {}).items()):
				found.append(row)
		return found

	def materialize(row, fields=None):
		if isinstance(row, dict):
			data = dict(row)
		else:
			data = row.as_dict()
		if fields:
			data = {field: data.get(field) for field in fields}
		return Row(data)

	class Database:
		def exists(self, doctype, name=None, cache=False):
			if name is None:
				return bool(WORLD.documents(doctype))
			return name in WORLD.documents(doctype)

		def get_value(self, doctype, name, field, *args, **kwargs):
			row = WORLD.documents(doctype).get(name)
			if row is None:
				return None
			if isinstance(field, (list, tuple)):
				return tuple(value_of(row, item) for item in field)
			return value_of(row, field)

		def has_column(self, doctype, fieldname):
			return True

		def set_value(self, doctype, name, values, update_modified=True):
			row = WORLD.documents(doctype)[name]
			for field, value in values.items():
				if isinstance(row, dict):
					row[field] = value
				else:
					row.set(field, value)

		def get_descendants(self, doctype, name):
			# frappe/database/database.py v16.65.0 lines 1478-1486
			# calls frappe/utils/nestedset.py get_descendants_of lines 419-433
			lft, rgt = self.get_value(doctype, name, ["lft", "rgt"])
			if rgt - lft <= 1:
				return []
			return [
				row["name"]
				for row in WORLD.documents(doctype).values()
				if isinstance(row, dict) and row["lft"] > lft and row["rgt"] < rgt
			]

		def sql(self, *args, **kwargs):
			raise AssertionError("save_group does not need a SQL query")

	class Document:
		"""Enough of frappe.model.document.Document for this save.

		insert sets the name before validate, then runs on_update.
		frappe/model/document.py v16.65.0 insert lines 711-752 and
		save lines 817-818. Permission Group autoname is field:group_name.
		"""

		def __init__(self, data=None):
			self.flags = Flags()
			if isinstance(data, dict):
				for key, value in data.items():
					self.set(key, value)

		def get(self, key, default=None):
			return self.__dict__.get(key, default)

		def set(self, key, value):
			if key in {"members", "rules"} and isinstance(value, list):
				children = []
				for row in value:
					children.append(row if isinstance(row, Document) else Document(row))
				self.__dict__[key] = children
				return
			self.__dict__[key] = value

		def as_dict(self):
			exported = {}
			for key, value in self.__dict__.items():
				if key == "flags" or key.startswith("_"):
					continue
				if isinstance(value, list):
					exported[key] = [item.as_dict() if isinstance(item, Document) else item for item in value]
				elif isinstance(value, Document):
					exported[key] = value.as_dict()
				else:
					exported[key] = value
			return exported

		def check_permission(self, *args, **kwargs):
			return True

		def save(self, *args, **kwargs):
			if self.get("__islocal") or not self.get("name"):
				return self.insert(*args, **kwargs)
			if hasattr(self, "validate"):
				self.validate()
			self._persist()
			if hasattr(self, "on_update"):
				self.on_update()
			return self

		def insert(self, *args, **kwargs):
			if self.get("doctype") == "Permission Group" and not self.get("name"):
				self.name = self.group_name
			elif not self.get("name"):
				self.name = f"{self.get('doctype')}-{len(WORLD.documents(self.get('doctype'))) + 1}"
			if hasattr(self, "validate"):
				self.validate()
			self._persist()
			if hasattr(self, "on_update"):
				self.on_update()
			self.set("__islocal", 0)
			return self

		def _persist(self):
			self.modified = WORLD.modified
			if not self.get("owner"):
				self.owner = WORLD.session_user
			WORLD.documents(self.doctype)[self.name] = self

	def get_doc(*args, **kwargs):
		if len(args) == 1 and isinstance(args[0], dict):
			data = dict(args[0])
			doctype = data.get("doctype")
			if doctype == "Permission Group":
				document = permission_group_cls()
				for key, value in data.items():
					document.set(key, value)
			else:
				document = Document(data)
			document.doctype = doctype
			document.flags = Flags()
			return document
		doctype, name = args[0], args[1]
		return WORLD.documents(doctype)[name]

	def new_doc(doctype, **kwargs):
		if doctype == "Permission Group":
			document = permission_group_cls()
		else:
			document = Document()
		document.doctype = doctype
		document.set("__islocal", 1)
		document.flags = Flags()
		for key, value in kwargs.items():
			document.set(key, value)
		return document

	def get_all(doctype, filters=None, fields=None, pluck=None, limit=None, **kwargs):
		rows = matching(doctype, filters)
		if limit:
			rows = rows[: int(limit)]
		if pluck:
			return [value_of(row, pluck) for row in rows]
		return [materialize(row, fields) for row in rows]

	def get_list(*args, **kwargs):
		return get_all(*args, **kwargs)

	def get_meta(doctype):
		return METAS[doctype]

	def only_for(roles, message=False):
		# frappe/__init__.py v16.65.0 lines 561-576
		if WORLD.session_user == "Administrator":
			return
		if isinstance(roles, str):
			roles = (roles,)
		if set(roles).isdisjoint(get_roles()):
			raise PermissionError

	def get_roles(username=None):
		return list(WORLD.roles.get(username or WORLD.session_user, []))

	def has_permission(*args, **kwargs):
		return True

	def throw(message, exc=None, title=None):
		raise (exc or ValidationError)(str(message))

	def whitelist(*args, **kwargs):
		def decorator(fn):
			return fn

		return decorator

	def parse_json(value):
		if isinstance(value, str):
			return json.loads(value)
		return value

	def _(message, *args, **kwargs):
		return message

	frappe_mod = types.ModuleType("frappe")
	frappe_mod.cint = _cint
	frappe_mod.cstr = _cstr
	frappe_mod._ = _
	frappe_mod.whitelist = whitelist
	frappe_mod.only_for = only_for
	frappe_mod.get_roles = get_roles
	frappe_mod.throw = throw
	frappe_mod.parse_json = parse_json
	frappe_mod.get_doc = get_doc
	frappe_mod.new_doc = new_doc
	frappe_mod.get_all = get_all
	frappe_mod.get_list = get_list
	frappe_mod.get_meta = get_meta
	frappe_mod.has_permission = has_permission
	frappe_mod.PermissionError = PermissionError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.TimestampMismatchError = TimestampMismatchError
	frappe_mod.DuplicateEntryError = DuplicateEntryError
	frappe_mod.db = Database()
	frappe_mod.session = types.SimpleNamespace(user=MANAGER)
	frappe_mod.local = types.SimpleNamespace(session=frappe_mod.session)
	frappe_mod.flags = types.SimpleNamespace()

	utils_mod = types.ModuleType("frappe.utils")
	utils_mod.cint = _cint
	utils_mod.cstr = _cstr
	utils_mod.get_datetime = _get_datetime

	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod

	from frappehero.permission_studio.doctype.permission_group.permission_group import (
		PermissionGroup,
	)

	global permission_group_cls
	permission_group_cls = PermissionGroup


_install_frappe_stub()

from frappehero.permission_studio.api import save_group  # noqa: E402


def _seed():
	WORLD.reset()
	WORLD.add("User", MEMBER, user_type="System User", enabled=1, full_name="Member", user_image=None)
	WORLD.add("User", MANAGER, user_type="System User", enabled=1, full_name="Manager", user_image=None)
	for name, is_tree in (
		("Company", 1),
		("Role", 0),
		("Sales Invoice", 0),
		("User", 0),
		("Permission Group", 0),
		("User Permission", 0),
		("Permission Group Grant", 0),
	):
		WORLD.add("DocType", name, is_tree=is_tree)
	WORLD.add("Company", PARENT, lft=1, rgt=6, is_group=1)
	WORLD.add("Company", CHILD, lft=2, rgt=5, is_group=1)
	WORLD.add("Company", GRANDCHILD, lft=3, rgt=4, is_group=0)
	WORLD.add("Role", "Sales User")
	WORLD.add("Sales Invoice", "SINV-PARENT", company=PARENT)
	WORLD.add("Sales Invoice", "SINV-CHILD", company=CHILD)
	WORLD.add("Sales Invoice", "SINV-GRAND", company=GRANDCHILD)


def _studio_rules():
	"""Same shape permission_studio.js payload() sends, lines 1185-1191."""
	return [
		{
			"reference_doctype": "Company",
			"for_value": PARENT,
			"apply_to_all_doctypes": 1,
			"applicable_for": "",
			"hide_descendants": 1,
			"is_default": 0,
		},
		{
			"reference_doctype": "Role",
			"for_value": "Sales User",
			"apply_to_all_doctypes": 1,
			"applicable_for": "",
			"hide_descendants": 1,
			"is_default": 0,
		},
	]


def _payload(name=None, modified=None):
	return {
		"name": name,
		"group_name": "Regional books",
		"description": "",
		"enabled": 1,
		"modified": modified,
		"members": [{"user": MEMBER}],
		"rules": _studio_rules(),
	}


def _rule(group, doctype):
	for row in group.get("rules") or []:
		if row.get("reference_doctype") == doctype:
			return row
	raise AssertionError(f"no {doctype} rule on {group.name}")


def _user_permissions(user, allow, for_value):
	import frappe

	return frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": allow, "for_value": for_value},
		fields=["name", "user", "allow", "for_value", "hide_descendants", "applicable_for", "is_default"],
	)


def _expanded_permissions(user):
	"""frappe/core/doctype/user_permission/user_permission.py get_user_permissions.

	v16.65.0 lines 129-143 and v15.130.1 lines 125-139.
	"""
	import frappe

	out = {}
	for perm in frappe.get_all(
		"User Permission",
		filters={"user": user},
		fields=["allow", "for_value", "applicable_for", "is_default", "hide_descendants"],
	):
		out.setdefault(perm.allow, []).append(
			{"doc": perm.for_value, "applicable_for": perm.applicable_for, "hide_descendants": perm.hide_descendants}
		)
		if not frappe.db.exists("DocType", perm.allow):
			continue
		meta = frappe.get_meta(perm.allow)
		if meta.is_nested_set() and not perm.hide_descendants:
			for doc in frappe.db.get_descendants(perm.allow, perm.for_value):
				out[perm.allow].append(
					{"doc": doc, "applicable_for": perm.applicable_for, "hide_descendants": perm.hide_descendants}
				)
	return out


def _allowed_docs(user_permissions, doctype):
	# frappe/permissions.py get_allowed_docs_for_doctype, v16.65.0 lines 796-812
	allowed = []
	for doc in user_permissions:
		if not doc.get("applicable_for") or doc.get("applicable_for") == doctype:
			allowed.append(doc.get("doc"))
	return allowed


def member_can_read(user, doctype, name):
	"""has_user_permission for this record.

	Self check: frappe/permissions.py v16.65.0 lines 384-411.
	Link check: same file lines 427-441, used for a document such as an invoice.
	List queries consume the same expanded docs in db_query.py add_user_permissions
	lines 1150-1168.
	"""
	import frappe

	permissions = _expanded_permissions(user)
	if doctype in permissions:
		allowed = _allowed_docs(permissions[doctype], doctype)
		if allowed and str(name) not in allowed:
			return False
	record = WORLD.documents(doctype)[name]
	for field in frappe.get_meta(doctype).get_link_fields():
		if field.get("ignore_user_permissions"):
			continue
		linked = record.get(field["fieldname"]) if isinstance(record, dict) else record.get(field["fieldname"])
		if not linked:
			continue
		if field["options"] not in permissions:
			continue
		allowed = _allowed_docs(permissions[field["options"]], doctype)
		if allowed and str(linked) not in allowed:
			return False
	return True


def _assert_hidden_descendants(test, group):
	company_rule = _rule(group, "Company")
	role_rule = _rule(group, "Role")
	test.assertEqual(company_rule.get("hide_descendants"), 1)
	test.assertEqual(role_rule.get("hide_descendants"), 0)

	company_permissions = _user_permissions(MEMBER, "Company", PARENT)
	test.assertEqual(len(company_permissions), 1)
	test.assertEqual(company_permissions[0].hide_descendants, 1)
	test.assertEqual(company_permissions[0].user, MEMBER)
	test.assertEqual(company_permissions[0].for_value, PARENT)

	test.assertTrue(member_can_read(MEMBER, "Company", PARENT))
	test.assertFalse(member_can_read(MEMBER, "Company", CHILD))
	test.assertFalse(member_can_read(MEMBER, "Company", GRANDCHILD))
	test.assertTrue(member_can_read(MEMBER, "Sales Invoice", "SINV-PARENT"))
	test.assertFalse(member_can_read(MEMBER, "Sales Invoice", "SINV-CHILD"))
	test.assertFalse(member_can_read(MEMBER, "Sales Invoice", "SINV-GRAND"))


class TestHideDescendantsSave(unittest.TestCase):
	def setUp(self):
		_seed()

	def test_new_studio_group_hides_descendants_of_the_permitted_company(self):
		result = save_group(_payload())
		group = __import__("frappe").get_doc("Permission Group", result["group"]["name"])
		_assert_hidden_descendants(self, group)

	def test_studio_json_payload_hides_descendants(self):
		result = save_group(json.dumps(_payload()))
		group = __import__("frappe").get_doc("Permission Group", result["group"]["name"])
		_assert_hidden_descendants(self, group)

	def test_resave_keeps_hide_descendants_that_were_already_stored(self):
		import frappe
		from frappehero.permission_studio.doctype.permission_group.permission_group import (
			PermissionGroup,
		)

		document = PermissionGroup(
			{
				"doctype": "Permission Group",
				"group_name": "Regional books",
				"description": "",
				"enabled": 1,
				"members": [{"user": MEMBER}],
				"rules": _studio_rules(),
			}
		)
		document.doctype = "Permission Group"
		document.flags = Flags()
		document.set("__islocal", 1)
		document.insert()
		self.assertEqual(_rule(document, "Company").get("hide_descendants"), 1)
		self.assertFalse(member_can_read(MEMBER, "Company", CHILD))

		result = save_group(_payload(name=document.name, modified=document.modified))
		group = frappe.get_doc("Permission Group", result["group"]["name"])
		_assert_hidden_descendants(self, group)


if __name__ == "__main__":
	unittest.main()
