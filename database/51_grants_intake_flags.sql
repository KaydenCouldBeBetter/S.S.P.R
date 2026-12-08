-- Grant intake by rooming role and flag operations separately from medication and allergy writes.
-- Enke might ask: Can an MA resolve a flag through SQL? The grant and actor checks both refuse it.
GRANT EXECUTE ON OBJECT::api.usp_Intake_Get TO role_ma, role_nurse, role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Intake_Save TO role_ma, role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Flag_Raise TO role_ma, role_nurse, role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Flag_List TO role_ma, role_nurse, role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Flag_Resolve TO role_nurse, role_provider;
GO
