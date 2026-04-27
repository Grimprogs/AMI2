terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

# ─────────────────────────────────────────────────────────────
# DATA SOURCES
# ─────────────────────────────────────────────────────────────

data "aws_ami" "amazon_linux_2023" {
  most_recent = true
  owners      = ["amazon"]
  filter {
    name   = "name"
    values = ["al2023-ami-*-x86_64"]
  }
}

data "aws_sqs_queue" "stage1" {
  name = "zg-pipeline-jobs"
}

data "aws_sqs_queue" "stage2" {
  name = "zg-stage2-jobs"
}

data "aws_sqs_queue" "stage3" {
  name = "zg-stage3-jobs"
}

data "aws_sqs_queue" "postproc" {
  name = "zg-postproc-jobs"
}

# ─────────────────────────────────────────────────────────────
# VPC
# ─────────────────────────────────────────────────────────────

resource "aws_vpc" "main" {
  cidr_block           = "10.0.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags = { Name = "${var.project}-vpc" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "${var.project}-igw" }
}

# Public subnets - for EC2 workers (need outbound internet for Gemini API)
resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.0.1.0/24"
  availability_zone       = "${var.aws_region}a"
  map_public_ip_on_launch = true
  tags = { Name = "${var.project}-public-a" }
}

resource "aws_subnet" "public_b" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.0.2.0/24"
  availability_zone       = "${var.aws_region}b"
  map_public_ip_on_launch = true
  tags = { Name = "${var.project}-public-b" }
}

# Private subnets - for RDS
resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.3.0/24"
  availability_zone = "${var.aws_region}a"
  tags = { Name = "${var.project}-private-a" }
}

resource "aws_subnet" "private_b" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.4.0/24"
  availability_zone = "${var.aws_region}b"
  tags = { Name = "${var.project}-private-b" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  tags = { Name = "${var.project}-public-rt" }
}

resource "aws_route_table_association" "public_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "public_b" {
  subnet_id      = aws_subnet.public_b.id
  route_table_id = aws_route_table.public.id
}

# ─────────────────────────────────────────────────────────────
# SECURITY GROUPS
# ─────────────────────────────────────────────────────────────

resource "aws_security_group" "ec2_workers" {
  name        = "${var.project}-ec2-workers"
  description = "EC2 worker instances - outbound only"
  vpc_id      = aws_vpc.main.id

  # No inbound - workers only poll SQS, never receive connections
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
    description = "Allow all outbound for Gemini API + AWS services"
  }

  tags = { Name = "${var.project}-ec2-sg" }
}

resource "aws_security_group" "rds" {
  name        = "${var.project}-rds"
  description = "RDS PostgreSQL - only accessible from EC2 workers"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.ec2_workers.id]
    description     = "PostgreSQL from EC2 workers only"
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.project}-rds-sg" }
}

# ─────────────────────────────────────────────────────────────
# IAM - EC2 INSTANCE ROLE
# ─────────────────────────────────────────────────────────────

resource "aws_iam_role" "ec2_worker" {
  name = "${var.project}-ec2-worker-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "ec2_worker_policy" {
  name = "${var.project}-ec2-worker-policy"
  role = aws_iam_role.ec2_worker.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "S3Access"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:HeadObject",
          "s3:ListBucket"
        ]
        Resource = [
          "arn:aws:s3:::${var.input_bucket}",
          "arn:aws:s3:::${var.input_bucket}/*",
          "arn:aws:s3:::${var.output_bucket}",
          "arn:aws:s3:::${var.output_bucket}/*"
        ]
      },
      {
        Sid    = "SQSAccess"
        Effect = "Allow"
        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:SendMessage",
          "sqs:GetQueueAttributes",
          "sqs:GetQueueUrl"
        ]
        Resource = "arn:aws:sqs:${var.aws_region}:${var.account_id}:zg-*"
      },
      {
        Sid    = "SecretsManagerAccess"
        Effect = "Allow"
        Action = ["secretsmanager:GetSecretValue"]
        Resource = "arn:aws:secretsmanager:${var.aws_region}:${var.account_id}:secret:${var.gemini_secret_name}*"
      },
      {
        Sid    = "SNSAccess"
        Effect = "Allow"
        Action = ["sns:Publish"]
        Resource = var.sns_topic_arn
      },
      {
        Sid    = "ECRAccess"
        Effect = "Allow"
        Action = [
          "ecr:GetAuthorizationToken",
          "ecr:BatchCheckLayerAvailability",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchGetImage"
        ]
        Resource = "*"
      },
      {
        Sid    = "CloudWatchLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "*"
      }
    ]
  })
}

resource "aws_iam_instance_profile" "ec2_worker" {
  name = "${var.project}-ec2-worker-profile"
  role = aws_iam_role.ec2_worker.name
}

# ─────────────────────────────────────────────────────────────
# IAM - LAMBDA EXECUTION ROLE
# ─────────────────────────────────────────────────────────────

resource "aws_iam_role" "lambda_trigger" {
  name = "${var.project}-lambda-trigger-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "lambda_trigger_policy" {
  name = "${var.project}-lambda-trigger-policy"
  role = aws_iam_role.lambda_trigger.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "S3Read"
        Effect = "Allow"
        Action = ["s3:HeadObject", "s3:GetObject", "s3:PutObject"]
        Resource = [
          "arn:aws:s3:::${var.input_bucket}/*",
          "arn:aws:s3:::${var.output_bucket}/*"
        ]
      },
      {
        Sid    = "SQSSend"
        Effect = "Allow"
        Action = ["sqs:SendMessage", "sqs:GetQueueUrl"]
        Resource = "arn:aws:sqs:${var.aws_region}:${var.account_id}:zg-*"
      },
      {
        Sid    = "Logs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "*"
      }
    ]
  })
}

# ─────────────────────────────────────────────────────────────
# RDS POSTGRESQL
# ─────────────────────────────────────────────────────────────

resource "aws_db_subnet_group" "main" {
  name       = "${var.project}-db-subnet-group"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
  tags       = { Name = "${var.project}-db-subnet-group" }
}

resource "aws_db_instance" "postgres" {
  identifier              = "${var.project}-db"
  engine                  = "postgres"
  engine_version          = "15"
  instance_class          = "db.t3.micro"
  allocated_storage       = 20
  max_allocated_storage   = 100
  storage_type            = "gp2"
  db_name                 = var.db_name
  username                = var.db_username
  password                = var.db_password
  db_subnet_group_name    = aws_db_subnet_group.main.name
  vpc_security_group_ids  = [aws_security_group.rds.id]
  skip_final_snapshot     = true
  deletion_protection     = false
  backup_retention_period = 7
  publicly_accessible     = false

  tags = { Name = "${var.project}-postgres" }
}

# ─────────────────────────────────────────────────────────────
# EC2 LAUNCH TEMPLATES (one per stage)
# ─────────────────────────────────────────────────────────────

locals {
  ecr_base = "${var.account_id}.dkr.ecr.${var.aws_region}.amazonaws.com"

  # User data script template - pulls and runs the correct Docker image
  user_data_template = <<-EOF
    #!/bin/bash
    yum update -y
    yum install -y docker
    systemctl start docker
    systemctl enable docker

    # Login to ECR
    aws ecr get-login-password --region ${var.aws_region} | \
      docker login --username AWS --password-stdin ${local.ecr_base}

    # Pull and run the container
    docker pull ${local.ecr_base}/survey-audit/STAGE_NAME:latest

    docker run -d \
      --restart=always \
      --name survey-worker \
      --log-driver=awslogs \
      --log-opt awslogs-region=${var.aws_region} \
      --log-opt awslogs-group=/survey-audit/STAGE_NAME \
      --log-opt awslogs-stream=$(curl -s http://169.254.169.254/latest/meta-data/instance-id) \
      -e INPUT_BUCKET=${var.input_bucket} \
      -e OUTPUT_BUCKET=${var.output_bucket} \
      -e AWS_DEFAULT_REGION=${var.aws_region} \
      -e SQS_QUEUE_URL=STAGE_SQS_URL \
      -e SQS_STAGE2_URL=${var.sqs_urls.stage2} \
      -e SQS_STAGE3_URL=${var.sqs_urls.stage3} \
      -e SQS_POSTPROC_URL=${var.sqs_urls.postproc} \
      -e SNS_TOPIC_ARN=${var.sns_topic_arn} \
      -e RDS_HOST=RDS_ENDPOINT \
      -e RDS_PORT=5432 \
      -e RDS_DBNAME=${var.db_name} \
      -e RDS_USER=${var.db_username} \
      -e RDS_PASSWORD=${var.db_password} \
      ${local.ecr_base}/survey-audit/STAGE_NAME:latest
  EOF
}

# CloudWatch Log Groups
resource "aws_cloudwatch_log_group" "stage1" {
  name              = "/survey-audit/stage1-asr"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "stage2" {
  name              = "/survey-audit/stage2-mapping"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "stage3" {
  name              = "/survey-audit/stage3-scoring"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "postproc" {
  name              = "/survey-audit/postprocessor"
  retention_in_days = 30
}

# Stage 1 Launch Template
resource "aws_launch_template" "stage1" {
  name_prefix   = "${var.project}-stage1-"
  image_id      = data.aws_ami.amazon_linux_2023.id
  instance_type = var.ec2_instance_type

  iam_instance_profile {
    name = aws_iam_instance_profile.ec2_worker.name
  }

  network_interfaces {
    associate_public_ip_address = true
    security_groups             = [aws_security_group.ec2_workers.id]
  }

  user_data = base64encode(replace(replace(replace(
    local.user_data_template,
    "STAGE_NAME", "stage1-asr"),
    "STAGE_SQS_URL", var.sqs_urls.stage1),
    "RDS_ENDPOINT", aws_db_instance.postgres.address
  ))

  tag_specifications {
    resource_type = "instance"
    tags = { Name = "${var.project}-stage1-worker" }
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
        volume_size           = 30
        volume_type           = "gp3"
        delete_on_termination = true
    }
}
}

# Stage 2 Launch Template
resource "aws_launch_template" "stage2" {
  name_prefix   = "${var.project}-stage2-"
  image_id      = data.aws_ami.amazon_linux_2023.id
  instance_type = var.ec2_instance_type

  iam_instance_profile {
    name = aws_iam_instance_profile.ec2_worker.name
  }

  network_interfaces {
    associate_public_ip_address = true
    security_groups             = [aws_security_group.ec2_workers.id]
  }

  user_data = base64encode(replace(replace(replace(
    local.user_data_template,
    "STAGE_NAME", "stage2-mapping"),
    "STAGE_SQS_URL", var.sqs_urls.stage2),
    "RDS_ENDPOINT", aws_db_instance.postgres.address
  ))

  tag_specifications {
    resource_type = "instance"
    tags = { Name = "${var.project}-stage2-worker" }
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
        volume_size           = 30
        volume_type           = "gp3"
        delete_on_termination = true
    }
}
}

# Stage 3 Launch Template
resource "aws_launch_template" "stage3" {
  name_prefix   = "${var.project}-stage3-"
  image_id      = data.aws_ami.amazon_linux_2023.id
  instance_type = var.ec2_instance_type

  iam_instance_profile {
    name = aws_iam_instance_profile.ec2_worker.name
  }

  network_interfaces {
    associate_public_ip_address = true
    security_groups             = [aws_security_group.ec2_workers.id]
  }

  user_data = base64encode(replace(replace(replace(
    local.user_data_template,
    "STAGE_NAME", "stage3-scoring"),
    "STAGE_SQS_URL", var.sqs_urls.stage3),
    "RDS_ENDPOINT", aws_db_instance.postgres.address
  ))

  tag_specifications {
    resource_type = "instance"
    tags = { Name = "${var.project}-stage3-worker" }
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
        volume_size           = 30
        volume_type           = "gp3"
        delete_on_termination = true
    }
}
}

# ─────────────────────────────────────────────────────────────
# AUTO SCALING GROUPS (one per stage)
# ─────────────────────────────────────────────────────────────

resource "aws_autoscaling_group" "stage1" {
  name                = "${var.project}-stage1-asg"
  min_size            = var.asg_min
  max_size            = var.asg_max
  desired_capacity    = var.asg_desired
  vpc_zone_identifier = [aws_subnet.public_a.id, aws_subnet.public_b.id]

  launch_template {
    id      = aws_launch_template.stage1.id
    version = "$Latest"
  }

  tag {
    key                 = "Name"
    value               = "${var.project}-stage1-worker"
    propagate_at_launch = true
  }
}

resource "aws_autoscaling_group" "stage2" {
  name                = "${var.project}-stage2-asg"
  min_size            = var.asg_min
  max_size            = var.asg_max
  desired_capacity    = var.asg_desired
  vpc_zone_identifier = [aws_subnet.public_a.id, aws_subnet.public_b.id]

  launch_template {
    id      = aws_launch_template.stage2.id
    version = "$Latest"
  }

  tag {
    key                 = "Name"
    value               = "${var.project}-stage2-worker"
    propagate_at_launch = true
  }
}

resource "aws_autoscaling_group" "stage3" {
  name                = "${var.project}-stage3-asg"
  min_size            = var.asg_min
  max_size            = var.asg_max
  desired_capacity    = var.asg_desired
  vpc_zone_identifier = [aws_subnet.public_a.id, aws_subnet.public_b.id]

  launch_template {
    id      = aws_launch_template.stage3.id
    version = "$Latest"
  }

  tag {
    key                 = "Name"
    value               = "${var.project}-stage3-worker"
    propagate_at_launch = true
  }
}

# ─────────────────────────────────────────────────────────────
# CLOUDWATCH ALARMS + AUTO SCALING POLICIES
# ─────────────────────────────────────────────────────────────

# Scale UP when queue has 10+ messages per instance
resource "aws_autoscaling_policy" "stage1_scale_up" {
  name                   = "${var.project}-stage1-scale-up"
  autoscaling_group_name = aws_autoscaling_group.stage1.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = 2
  cooldown               = 120
}

resource "aws_autoscaling_policy" "stage1_scale_down" {
  name                   = "${var.project}-stage1-scale-down"
  autoscaling_group_name = aws_autoscaling_group.stage1.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = -1
  cooldown               = 300
}

resource "aws_cloudwatch_metric_alarm" "stage1_queue_high" {
  alarm_name          = "${var.project}-stage1-queue-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Average"
  threshold           = 10
  alarm_actions       = [aws_autoscaling_policy.stage1_scale_up.arn]
  dimensions = {
    QueueName = "zg-pipeline-jobs"
  }
}

resource "aws_cloudwatch_metric_alarm" "stage1_queue_low" {
  alarm_name          = "${var.project}-stage1-queue-low"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 3
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Average"
  threshold           = 2
  alarm_actions       = [aws_autoscaling_policy.stage1_scale_down.arn]
  dimensions = {
    QueueName = "zg-pipeline-jobs"
  }
}

# Repeat same pattern for Stage 2
resource "aws_autoscaling_policy" "stage2_scale_up" {
  name                   = "${var.project}-stage2-scale-up"
  autoscaling_group_name = aws_autoscaling_group.stage2.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = 2
  cooldown               = 120
}

resource "aws_autoscaling_policy" "stage2_scale_down" {
  name                   = "${var.project}-stage2-scale-down"
  autoscaling_group_name = aws_autoscaling_group.stage2.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = -1
  cooldown               = 300
}

resource "aws_cloudwatch_metric_alarm" "stage2_queue_high" {
  alarm_name          = "${var.project}-stage2-queue-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Average"
  threshold           = 10
  alarm_actions       = [aws_autoscaling_policy.stage2_scale_up.arn]
  dimensions = {
    QueueName = "zg-stage2-jobs"
  }
}

resource "aws_cloudwatch_metric_alarm" "stage2_queue_low" {
  alarm_name          = "${var.project}-stage2-queue-low"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 3
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Average"
  threshold           = 2
  alarm_actions       = [aws_autoscaling_policy.stage2_scale_down.arn]
  dimensions = {
    QueueName = "zg-stage2-jobs"
  }
}

# Stage 3
resource "aws_autoscaling_policy" "stage3_scale_up" {
  name                   = "${var.project}-stage3-scale-up"
  autoscaling_group_name = aws_autoscaling_group.stage3.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = 2
  cooldown               = 120
}

resource "aws_autoscaling_policy" "stage3_scale_down" {
  name                   = "${var.project}-stage3-scale-down"
  autoscaling_group_name = aws_autoscaling_group.stage3.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = -1
  cooldown               = 300
}

resource "aws_cloudwatch_metric_alarm" "stage3_queue_high" {
  alarm_name          = "${var.project}-stage3-queue-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Average"
  threshold           = 10
  alarm_actions       = [aws_autoscaling_policy.stage3_scale_up.arn]
  dimensions = {
    QueueName = "zg-stage3-jobs"
  }
}

resource "aws_cloudwatch_metric_alarm" "stage3_queue_low" {
  alarm_name          = "${var.project}-stage3-queue-low"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 3
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Average"
  threshold           = 2
  alarm_actions       = [aws_autoscaling_policy.stage3_scale_down.arn]
  dimensions = {
    QueueName = "zg-stage3-jobs"
  }
}

# ─────────────────────────────────────────────────────────────
# LAMBDA - TRIGGER
# ─────────────────────────────────────────────────────────────

data "archive_file" "trigger_lambda" {
  type        = "zip"
  source_file = "${path.module}/../../services/trigger-lambda/lambda_function.py"
  output_path = "${path.module}/lambda_trigger.zip"
}

resource "aws_lambda_function" "trigger" {
  filename         = data.archive_file.trigger_lambda.output_path
  function_name    = "${var.project}-trigger"
  role             = aws_iam_role.lambda_trigger.arn
  handler          = "lambda_function.lambda_handler"
  runtime          = "python3.11"
  source_code_hash = data.archive_file.trigger_lambda.output_base64sha256
  timeout          = 30

  environment {
    variables = {
      SQS_QUEUE_URL = var.sqs_urls.stage1
      INPUT_BUCKET  = var.input_bucket
      OUTPUT_BUCKET = var.output_bucket
    }
  }
}

# Allow S3 to invoke the Lambda
resource "aws_lambda_permission" "s3_invoke" {
  statement_id  = "AllowS3Invoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.trigger.function_name
  principal     = "s3.amazonaws.com"
  source_arn    = "arn:aws:s3:::${var.input_bucket}"
}

# Wire S3 upload event → Lambda
resource "aws_s3_bucket_notification" "input_trigger" {
  bucket = var.input_bucket

  lambda_function {
    lambda_function_arn = aws_lambda_function.trigger.arn
    events              = ["s3:ObjectCreated:*"]
  }

  depends_on = [aws_lambda_permission.s3_invoke]
}

# Postprocessor Launch Template
resource "aws_launch_template" "postproc" {
  name_prefix   = "${var.project}-postproc-"
  image_id      = data.aws_ami.amazon_linux_2023.id
  instance_type = var.ec2_instance_type

  iam_instance_profile {
    name = aws_iam_instance_profile.ec2_worker.name
  }

  network_interfaces {
    associate_public_ip_address = true
    security_groups             = [aws_security_group.ec2_workers.id]
  }

  user_data = base64encode(replace(replace(replace(
    local.user_data_template,
    "STAGE_NAME", "postprocessor"),
    "STAGE_SQS_URL", var.sqs_urls.postproc),
    "RDS_ENDPOINT", aws_db_instance.postgres.address
  ))

  tag_specifications {
    resource_type = "instance"
    tags = { Name = "${var.project}-postproc-worker" }
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 30
      volume_type           = "gp3"
      delete_on_termination = true
    }
  }
}

resource "aws_autoscaling_group" "postproc" {
  name                = "${var.project}-postprocessor-asg"
  min_size            = 1
  max_size            = 10
  desired_capacity    = 1
  vpc_zone_identifier = [aws_subnet.public_a.id, aws_subnet.public_b.id]

  launch_template {
    id      = aws_launch_template.postproc.id
    version = "$Latest"
  }

  tag {
    key                 = "Name"
    value               = "${var.project}-postproc-worker"
    propagate_at_launch = true
  }
}
