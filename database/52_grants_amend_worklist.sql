-- US-21 and US-27. Grant each role only the procedure it needs.
-- Enke might ask why MA can open Today but cannot list amendments: the two contracts have separate grants.
GRANT EXECUTE ON OBJECT::api.usp_Amendment_Record TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Amendment_List TO role_provider, role_nurse, role_manager;
GRANT EXECUTE ON OBJECT::api.usp_Worklist_List TO role_provider, role_nurse, role_ma;
GO
