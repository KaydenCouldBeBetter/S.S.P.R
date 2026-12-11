-- Run as deploy, after migrate and after the procedures exist.
-- This file is the access matrix. Roles receive EXECUTE on procedures and nothing else.
SET NOCOUNT ON;
GO
-- Accounts are disabled, never deleted (US-02). DENY overrides the schema-wide grant in 03.
DENY DELETE ON OBJECT::web.StaffUser TO web_app;
-- Roles are set when an account is created and never changed in place; the serving login can't change one.
DENY UPDATE ON OBJECT::web.StaffUser (RoleCode) TO web_app;
-- Django's connection logs sign-in and account events, and can do nothing else outside web.
GRANT EXECUTE ON OBJECT::audit.usp_LogSecurityEvent TO web_app;
GO
-- Provider ---------------------------------------------------------------------------------------
GRANT EXECUTE ON OBJECT::api.usp_Patient_Search              TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Patient_Get                 TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Patient_GetSummary          TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_List              TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_Get               TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_SetStatus         TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_TakeOver          TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_Sign              TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_List                 TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Note_Save                   TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Note_Get                    TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Addendum_Add                TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_EncounterDiagnosis_Save     TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_EncounterDiagnosis_MarkError TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_DiagnosisCode_Search        TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Medication_List             TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Medication_Save             TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Medication_History          TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Allergy_List                TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Allergy_Save                TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_ListReview_Add              TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Problem_List                TO role_provider;
GRANT EXECUTE ON OBJECT::api.usp_Problem_Save                TO role_provider;
GO
-- Nurse ------------------------------------------------------------------------------------------
GRANT EXECUTE ON OBJECT::api.usp_Patient_Search       TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Patient_Get          TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Patient_GetSummary   TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_List       TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_Get        TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_SetStatus  TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_Save          TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_MarkError     TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_List          TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Note_Get             TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Medication_List      TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Medication_Save      TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Medication_History   TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Allergy_List         TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Allergy_Save         TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_ListReview_Add       TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_Problem_List         TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_BreakGlass_Start     TO role_nurse;
GRANT EXECUTE ON OBJECT::api.usp_BreakGlass_GetChart  TO role_nurse;
GO
-- Medical Assistant ------------------------------------------------------------------------------
GRANT EXECUTE ON OBJECT::api.usp_Patient_Search          TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Patient_Get             TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Patient_GetRoomingView  TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_List          TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_Get           TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_SetStatus     TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_Save             TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_MarkError        TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Vitals_List             TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Medication_List         TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Medication_History      TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Allergy_List            TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_Problem_List            TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_BreakGlass_Start        TO role_ma;
GRANT EXECUTE ON OBJECT::api.usp_BreakGlass_GetChart     TO role_ma;
GO
-- Front Desk: demographics, insurance and check-in. No clinical content. --------------------------
GRANT EXECUTE ON OBJECT::api.usp_Patient_Search         TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Patient_Get            TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Patient_Register       TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Patient_UpdateContact  TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Patient_CorrectIdentity  TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Payer_List             TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Insurance_List         TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Insurance_Save         TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Provider_List          TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_CheckIn      TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_CancelCheckIn      TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_List         TO role_frontdesk;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_Get          TO role_frontdesk;
GO
-- Billing ----------------------------------------------------------------------------------------
GRANT EXECUTE ON OBJECT::api.usp_Patient_Search   TO role_billing;
GRANT EXECUTE ON OBJECT::api.usp_Patient_Get      TO role_billing;
GRANT EXECUTE ON OBJECT::api.usp_Payer_List       TO role_billing;
GRANT EXECUTE ON OBJECT::api.usp_Insurance_List   TO role_billing;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_List   TO role_billing;
GRANT EXECUTE ON OBJECT::api.usp_Encounter_Get    TO role_billing;
GO
-- Practice Manager: limited patient lookup and practice settings. ---------------------------
GRANT EXECUTE ON OBJECT::api.usp_Patient_Lookup       TO role_manager;
GRANT EXECUTE ON OBJECT::api.usp_PracticeSetting_Get  TO role_manager;
GRANT EXECUTE ON OBJECT::api.usp_PracticeSetting_Save TO role_manager;
GO
-- Reports ------------------------------------------------------------------------------------------
GRANT EXECUTE ON OBJECT::rpt.usp_FollowUpDue             TO role_provider;
GRANT EXECUTE ON OBJECT::rpt.usp_FollowUpDue             TO role_nurse;
GRANT EXECUTE ON OBJECT::rpt.usp_BloodPressureAboveGoal  TO role_provider;
GRANT EXECUTE ON OBJECT::rpt.usp_BloodPressureAboveGoal  TO role_nurse;
GRANT EXECUTE ON OBJECT::rpt.usp_BillingEncounters       TO role_billing;
GRANT EXECUTE ON OBJECT::rpt.usp_EncountersMissingCodes  TO role_billing;
GRANT EXECUTE ON OBJECT::rpt.usp_EncountersMissingCodes  TO role_provider;
GRANT EXECUTE ON OBJECT::rpt.usp_VisitVolume             TO role_manager;
GRANT EXECUTE ON OBJECT::rpt.usp_AccessByPatient         TO role_manager;
GRANT EXECUTE ON OBJECT::rpt.usp_AccessByUser            TO role_manager;
GRANT EXECUTE ON OBJECT::rpt.usp_SecurityEvents          TO role_manager;
GRANT EXECUTE ON OBJECT::rpt.usp_SecurityEvents          TO role_sysadmin;
GRANT EXECUTE ON OBJECT::rpt.usp_PatientExport           TO role_provider;
GRANT EXECUTE ON OBJECT::rpt.usp_PatientExport           TO role_manager;
GO
-- System Admin administers accounts through Django. Its only procedure is the security-events
-- report, which carries no patient identifiers for that role.
