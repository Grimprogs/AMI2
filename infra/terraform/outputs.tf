output "rds_endpoint" {
  description = "RDS PostgreSQL endpoint - add to .env as RDS_HOST"
  value       = aws_db_instance.postgres.address
}

output "rds_port" {
  value = aws_db_instance.postgres.port
}

output "vpc_id" {
  value = aws_vpc.main.id
}

output "stage1_asg_name" {
  value = aws_autoscaling_group.stage1.name
}

output "stage2_asg_name" {
  value = aws_autoscaling_group.stage2.name
}

output "stage3_asg_name" {
  value = aws_autoscaling_group.stage3.name
}

output "lambda_trigger_arn" {
  value = aws_lambda_function.trigger.arn
}
