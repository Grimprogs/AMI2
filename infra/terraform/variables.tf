variable "aws_region" {
  default = "ap-south-1"
}

variable "account_id" {
  default = "585438039569"
}

variable "project" {
  default = "survey-audit"
}

variable "input_bucket" {
  default = "zaudio-preprocessed"
}

variable "output_bucket" {
  default = "zprocessed-results"
}

variable "gemini_secret_name" {
  default = "survey-audit/gemini-api-key"
}

variable "db_name" {
  default = "surveyaudit"
}

variable "db_username" {
  default = "auditadmin"
}

variable "db_password" {
  description = "RDS master password - set in terraform.tfvars, never hardcode"
  sensitive   = true
}

variable "ec2_instance_type" {
  default = "t3.medium"
}

variable "asg_min" {
  default = 2
}

variable "asg_max" {
  default = 20
}

variable "asg_desired" {
  default = 2
}

variable "sqs_urls" {
  default = {
    stage1   = "https://sqs.ap-south-1.amazonaws.com/585438039569/zg-pipeline-jobs"
    stage2   = "https://sqs.ap-south-1.amazonaws.com/585438039569/zg-stage2-jobs"
    stage3   = "https://sqs.ap-south-1.amazonaws.com/585438039569/zg-stage3-jobs"
    postproc = "https://sqs.ap-south-1.amazonaws.com/585438039569/zg-postproc-jobs"
  }
}

variable "sns_topic_arn" {
  default = "arn:aws:sns:ap-south-1:585438039569:survey-audit-notifications"
}
