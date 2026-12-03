-- Run as deploy. Code lists. Not patient data.
SET NOCOUNT ON;
GO
IF OBJECT_ID(N'ref.DiagnosisCode', N'U') IS NULL
CREATE TABLE ref.DiagnosisCode (
    Code        varchar(8)    NOT NULL CONSTRAINT PK_DiagnosisCode PRIMARY KEY,
    Description nvarchar(250) NOT NULL,
    Category    varchar(30)   NULL,
    IsChronic   bit           NOT NULL CONSTRAINT DF_DiagnosisCode_IsChronic DEFAULT 0,
    IsActive    bit           NOT NULL CONSTRAINT DF_DiagnosisCode_IsActive DEFAULT 1,
    CONSTRAINT CK_DiagnosisCode_Code CHECK (Code LIKE '[A-Z][0-9]%')
);
GO
IF OBJECT_ID(N'ref.Payer', N'U') IS NULL
CREATE TABLE ref.Payer (
    PayerId   int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Payer PRIMARY KEY,
    PayerName nvarchar(100)     NOT NULL CONSTRAINT UQ_Payer_Name UNIQUE,
    PayerType varchar(12)       NOT NULL,
    CONSTRAINT CK_Payer_Type CHECK (PayerType IN ('Commercial', 'Medicare', 'Medicaid', 'SelfPay', 'Other'))
);
GO
